# routes/websocket/migration_websocket.py

import json
import logging
import asyncio
from typing import Dict, Any, Optional
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, WebSocketException
from datetime import datetime

from services.websocket.couchdb_change_monitor import CouchDBChangeMonitor
from services.websocket.progress_formatter import ProgressFormatter
from services.audit_services.migration_audit_service import get_audit_service

logger = logging.getLogger(__name__)

router = APIRouter()

# Global WebSocket manager
class WebSocketManager:
    def __init__(self):
        self.active_connections: Dict[str, WebSocket] = {}
        self.monitors: Dict[str, CouchDBChangeMonitor] = {}
        self.formatter = ProgressFormatter()
    
    async def connect(self, websocket: WebSocket, connection_id: str):
        """Accept WebSocket connection and store it"""
        await websocket.accept()
        self.active_connections[connection_id] = websocket
        logger.info(f"✅ WebSocket connected: {connection_id}")
    
    def disconnect(self, connection_id: str):
        """Remove WebSocket connection"""
        if connection_id in self.active_connections:
            del self.active_connections[connection_id]
        if connection_id in self.monitors:
            self.monitors[connection_id].stop_monitoring()
            del self.monitors[connection_id]
        logger.info(f"❌ WebSocket disconnected: {connection_id}")
    
    async def send_message(self, connection_id: str, message: dict):
        """Send message to specific WebSocket connection"""
        if connection_id in self.active_connections:
            try:
                await self.active_connections[connection_id].send_text(json.dumps(message))
                logger.debug(f"📤 Sent to {connection_id}: {message.get('event_type', 'unknown')}")
            except Exception as e:
                logger.error(f"❌ Failed to send message to {connection_id}: {e}")
                self.disconnect(connection_id)

manager = WebSocketManager()


@router.websocket("/ws/migration/{source_type}/{source_schema}/{target_schema}")
async def migration_progress_websocket(
    websocket: WebSocket, 
    source_type: str, 
    source_schema: str, 
    target_schema: str
):
    """
    Real-time WebSocket endpoint for migration progress streaming
    NO HARDCODING - uses dynamic parameters
    """
    # Generate unique connection ID
    connection_id = f"ws_{source_type}_{source_schema}_{target_schema}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    
    # Generate audit document ID using the same logic as migration_audit_service
    try:
        audit_service = get_audit_service()
        audit_doc_id = audit_service.generate_audit_document_id(
            source_type=source_type,
            source_schema=source_schema,
            target_schema=target_schema
        )
    except Exception as e:
        logger.error(f"❌ Failed to generate audit document ID: {e}")
        await websocket.close(code=1011, reason="Internal server error")
        return
    
    logger.info(f"🌐 WebSocket connection request: {connection_id}")
    logger.info(f"📋 Monitoring audit document: {audit_doc_id}")
    
    try:
        # Accept the WebSocket connection
        await manager.connect(websocket, connection_id)
        
        # Send initial connection confirmation
        await manager.send_message(connection_id, {
            "event_type": "connection_established",
            "connection_id": connection_id,
            "audit_document_id": audit_doc_id,
            "monitoring": {
                "source_type": source_type,
                "source_schema": source_schema,
                "target_schema": target_schema
            },
            "timestamp": datetime.utcnow().isoformat()
        })
        
        # Start CouchDB change monitoring
        monitor = CouchDBChangeMonitor(manager, connection_id)
        manager.monitors[connection_id] = monitor
        
        # Start monitoring in background task
        monitor_task = asyncio.create_task(
            monitor.start_monitoring(audit_doc_id)
        )
        
        # Keep connection alive and handle client messages
        while True:
            try:
                # Wait for client messages (like ping/pong for keep-alive)
                data = await websocket.receive_text()
                client_message = json.loads(data) if data else {}
                
                # Handle client commands
                if client_message.get("command") == "ping":
                    await manager.send_message(connection_id, {
                        "event_type": "pong",
                        "timestamp": datetime.utcnow().isoformat()
                    })
                elif client_message.get("command") == "status":
                    # Send current status
                    current_status = await monitor.get_current_status()
                    await manager.send_message(connection_id, {
                        "event_type": "current_status",
                        "data": current_status,
                        "timestamp": datetime.utcnow().isoformat()
                    })
                    
            except WebSocketDisconnect:
                logger.info(f"🔌 Client disconnected: {connection_id}")
                break
            except json.JSONDecodeError:
                logger.warning(f"⚠️ Invalid JSON from client: {connection_id}")
                continue
            except Exception as e:
                logger.error(f"❌ Error handling client message: {e}")
                break
                
    except WebSocketException as e:
        logger.error(f"❌ WebSocket exception: {e}")
        await manager.send_message(connection_id, {
            "event_type": "error",
            "error": str(e),
            "timestamp": datetime.utcnow().isoformat()
        })
    except Exception as e:
        logger.error(f"❌ Unexpected error in WebSocket handler: {e}")
        try:
            await websocket.close(code=1011, reason="Internal server error")
        except:
            pass
    finally:
        # Cleanup
        if 'monitor_task' in locals():
            monitor_task.cancel()
        manager.disconnect(connection_id)


@router.get("/ws/status")
def websocket_status():
    """Get current WebSocket connections status"""
    return {
        "status": "healthy",
        "active_connections": len(manager.active_connections),
        "active_monitors": len(manager.monitors),
        "connections": list(manager.active_connections.keys()),
        "timestamp": datetime.utcnow().isoformat()
    }
