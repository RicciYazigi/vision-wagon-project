from fastapi import FastAPI, HTTPException, BackgroundTasks, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import aio_pika
import json
import os
import httpx
import asyncio
import uuid
import contextvars
from typing import List, Dict, Any, Optional
from datetime import datetime, UTC
import logging
from contextlib import asynccontextmanager
from database import init_db, SessionLocal, EventModel, TaskModel
from sqlalchemy import select

# Configurar logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - [req_id=%(request_id)s] - %(message)s'
)
logger = logging.getLogger(__name__)

# Context variable para el request_id
request_id_contextvar = contextvars.ContextVar("request_id", default="N/A")

# Filtro para agregar request_id a los logs desde el contextvar
class RequestIdFilter(logging.Filter):
    def filter(self, record):
        record.request_id = request_id_contextvar.get()
        return True

# Aplicar el filtro a todos los handlers del logger raíz para capturar logs de librerías también
for handler in logging.root.handlers:
    handler.addFilter(RequestIdFilter())
logger.addFilter(RequestIdFilter())

# Variables globales para conexiones
rabbitmq_connection = None
rabbitmq_channel = None

async def start_event_consumer():
    """Iniciar consumidor de eventos (placeholder)"""
    # En una implementación real, aquí se configuraría el consumidor de RabbitMQ
    logger.info("Event consumer started (placeholder)")

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Gestión del ciclo de vida de la aplicación"""
    global rabbitmq_connection, rabbitmq_channel

    try:
        # Inicializar base de datos
        await init_db()
        logger.info("Database initialized successfully")

        # Configurar RabbitMQ de forma asíncrona
        rabbitmq_connection = await aio_pika.connect_robust(RABBITMQ_URL)
        rabbitmq_channel = await rabbitmq_connection.channel()

        # Declarar colas
        await rabbitmq_channel.declare_queue("nomada_events", durable=True)
        await rabbitmq_channel.declare_queue("campaign_tasks", durable=True)

        logger.info("Connected to RabbitMQ (async) successfully")

        # Iniciar consumidor de eventos en background
        consumer_task = asyncio.create_task(start_event_consumer())

        yield

        # Shutdown
        consumer_task.cancel()
        if rabbitmq_connection:
            await rabbitmq_connection.close()
            logger.info("RabbitMQ connection closed")

    except Exception as e:
        logger.error(f"Error in lifespan: {e}")
        yield

app = FastAPI(title="Nómada Alpha API", version="0.1.0", lifespan=lifespan)

@app.middleware("http")
async def add_request_id(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
    request_id_contextvar.set(request_id)
    request.state.request_id = request_id

    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response

# Configuración
RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672/")
VISION_WAGON_URL = os.getenv("VISION_WAGON_URL", "http://vision_wagon:8000")
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:8080").split(",")

# Configurar CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Modelos Pydantic
class CampaignRequest(BaseModel):
    name: str
    description: Optional[str] = None
    campaign_type: Optional[str] = None
    target_audience: Optional[str] = None
    budget: Optional[int] = None
    config: Optional[Dict[str, Any]] = None

class TaskRequest(BaseModel):
    campaign_id: int
    action_type: str
    context: Optional[Dict[str, Any]] = None

class EventMessage(BaseModel):
    event_type: str
    data: Dict[str, Any]
    timestamp: str


# Endpoints básicos
@app.get("/")
async def root():
    return {
        "service": "Nómada Alpha API",
        "version": "0.1.0",
        "status": "running",
        "timestamp": datetime.now(UTC).isoformat()
    }

@app.get("/health")
async def health_check():
    """Health check endpoint"""
    health_status = {
        "status": "healthy",
        "timestamp": datetime.now(UTC).isoformat(),
        "services": {
            "api": "running",
            "rabbitmq": "connected" if rabbitmq_connection and not rabbitmq_connection.is_closed else "disconnected",
            "vision_wagon": "unknown"
        }
    }
    
    # Verificar conexión con Vision Wagon Core
    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(f"{VISION_WAGON_URL}/health", timeout=5.0)
            health_status["services"]["vision_wagon"] = "connected" if response.status_code == 200 else "error"
    except Exception:
        health_status["services"]["vision_wagon"] = "disconnected"
    
    return health_status

# Endpoints de campañas
@app.post("/campaigns")
async def create_campaign(campaign: CampaignRequest):
    """Crear una nueva campaña a través de Vision Wagon Core"""
    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{VISION_WAGON_URL}/campaigns",
                json=campaign.model_dump(),
                timeout=30.0
            )
            
            if response.status_code == 200:
                campaign_data = response.json()
                
                # Persistir y publicar evento de campaña creada
                event_payload = {
                    "event_type": "campaign_created",
                    "data": campaign_data,
                    "timestamp": datetime.now(UTC).isoformat()
                }

                async with SessionLocal() as session:
                    db_event = EventModel(
                        event_type=event_payload["event_type"],
                        data=event_payload["data"]
                    )
                    session.add(db_event)
                    await session.commit()

                await publish_event(event_payload)
                
                return campaign_data
            else:
                raise HTTPException(status_code=response.status_code, detail=response.text)
                
    except httpx.RequestError as e:
        logger.error(f"Error connecting to Vision Wagon Core: {e}")
        raise HTTPException(status_code=503, detail="Vision Wagon Core unavailable")

@app.get("/campaigns")
async def list_campaigns():
    """Obtener lista de campañas"""
    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(f"{VISION_WAGON_URL}/campaigns", timeout=30.0)
            
            if response.status_code == 200:
                return response.json()
            else:
                raise HTTPException(status_code=response.status_code, detail=response.text)
                
    except httpx.RequestError as e:
        logger.error(f"Error connecting to Vision Wagon Core: {e}")
        raise HTTPException(status_code=503, detail="Vision Wagon Core unavailable")

@app.get("/campaigns/{campaign_id}")
async def get_campaign(campaign_id: int):
    """Obtener detalles de una campaña específica"""
    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(f"{VISION_WAGON_URL}/campaigns/{campaign_id}", timeout=30.0)
            
            if response.status_code == 200:
                return response.json()
            elif response.status_code == 404:
                raise HTTPException(status_code=404, detail="Campaign not found")
            else:
                raise HTTPException(status_code=response.status_code, detail=response.text)
                
    except httpx.RequestError as e:
        logger.error(f"Error connecting to Vision Wagon Core: {e}")
        raise HTTPException(status_code=503, detail="Vision Wagon Core unavailable")

# Endpoints de tareas
@app.post("/tasks")
async def create_task(task: TaskRequest, background_tasks: BackgroundTasks):
    """Crear una nueva tarea y enviarla a la cola"""
    try:
        # Persistir tarea
        async with SessionLocal() as session:
            db_task = TaskModel(
                campaign_id=task.campaign_id,
                action_type=task.action_type,
                context=task.context or {},
                status="queued"
            )
            session.add(db_task)
            await session.commit()
            await session.refresh(db_task)
            task_id = db_task.id

        # Enviar tarea a RabbitMQ
        task_message = {
            "task_id": task_id,
            "campaign_id": task.campaign_id,
            "action_type": task.action_type,
            "context": task.context or {},
            "created_at": datetime.now(UTC).isoformat()
        }
        
        background_tasks.add_task(publish_task, task_message)
        
        return {
            "status": "task_queued",
            "task": task_message,
            "message": "Task has been queued for processing"
        }
        
    except Exception as e:
        logger.error(f"Error creating task: {e}")
        raise HTTPException(status_code=500, detail="Failed to create task")

@app.post("/tasks/execute")
async def execute_task(task: TaskRequest):
    """Ejecutar una tarea directamente a través de Vision Wagon Core"""
    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{VISION_WAGON_URL}/tasks/execute",
                json=task.model_dump(),
                timeout=60.0
            )
            
            if response.status_code == 200:
                result = response.json()
                
                # Persistir y publicar evento de tarea ejecutada
                event_payload = {
                    "event_type": "task_executed",
                    "data": result,
                    "timestamp": datetime.now(UTC).isoformat()
                }

                async with SessionLocal() as session:
                    db_event = EventModel(
                        event_type=event_payload["event_type"],
                        data=event_payload["data"]
                    )
                    session.add(db_event)
                    await session.commit()

                await publish_event(event_payload)
                
                return result
            else:
                raise HTTPException(status_code=response.status_code, detail=response.text)
                
    except httpx.RequestError as e:
        logger.error(f"Error connecting to Vision Wagon Core: {e}")
        raise HTTPException(status_code=503, detail="Vision Wagon Core unavailable")

# Endpoints de eventos
@app.get("/events")
async def get_recent_events(limit: int = 20):
    """Obtener eventos recientes de la base de datos"""
    async with SessionLocal() as session:
        stmt = select(EventModel).order_by(EventModel.timestamp.desc()).limit(limit)
        result = await session.execute(stmt)
        events = result.scalars().all()

        return {
            "events": [
                {
                    "id": event.id,
                    "event_type": event.event_type,
                    "timestamp": event.timestamp.isoformat(),
                    "data": event.data
                }
                for event in events
            ],
            "total": len(events)
        }

# Funciones auxiliares
async def publish_event(event_data: Dict[str, Any]):
    """Publicar un evento a RabbitMQ"""
    try:
        if rabbitmq_channel:
            await rabbitmq_channel.default_exchange.publish(
                aio_pika.Message(
                    body=json.dumps(event_data).encode(),
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT
                ),
                routing_key='nomada_events'
            )
            logger.info(f"Event published: {event_data['event_type']}")
    except Exception as e:
        logger.error(f"Failed to publish event: {e}")

async def publish_task(task_data: Dict[str, Any]):
    """Publicar una tarea a RabbitMQ"""
    try:
        if rabbitmq_channel:
            await rabbitmq_channel.default_exchange.publish(
                aio_pika.Message(
                    body=json.dumps(task_data).encode(),
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT
                ),
                routing_key='campaign_tasks'
            )
            logger.info(f"Task published: {task_data}")
    except Exception as e:
        logger.error(f"Failed to publish task: {e}")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8080)

