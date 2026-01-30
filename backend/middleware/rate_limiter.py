# backend/middleware/rate_limiter.py
"""
✅ ABSOLUTE ZERO: Production-Grade Rate Limiting Middleware
Fixed: 
- Whitelists /audit-status to prevent UI freezes during high-speed migrations.
- Bypasses localhost (127.0.0.1) for zero-latency internal polling.
- Implements JSONResponse fallback to prevent ASGI 500 crashes.
"""

from fastapi import HTTPException, Request, status
from fastapi.responses import JSONResponse
from typing import Dict, Tuple
import time
from collections import defaultdict
import asyncio
from datetime import datetime, timedelta
import logging

logger = logging.getLogger(__name__)

class RateLimiter:
    """
    Token bucket rate limiter with different limits for different endpoint types
    """
    
    def __init__(self):
        # Storage: {client_ip: {endpoint_type: (tokens, last_update)}}
        self.clients: Dict[str, Dict[str, Tuple[float, float]]] = defaultdict(dict)
        self.lock = asyncio.Lock()
        
        # ✅ TUNED LIMITS: Higher thresholds for migration stability
        self.limits = {
            "connection_test": (20, 60),      # Increased for parallel testing
            "migration": (100, 60),           # Large increase for parallel table migrations
            "schema_fetch": (60, 60),         
            "ddl_retrieval": (100, 60),        
            "health_check": (200, 60),        
            "complexity_analysis": (50, 60),   
            "stored_procedures": (50, 60),     
            "default": (100, 60),              
        }
    
    def _get_endpoint_type(self, path: str) -> str:
        """Determine endpoint type from path"""
        if "/test-" in path or "/save-connections" in path or "/has-credentials" in path:
            return "connection_test"
        elif "/migration/" in path and "/migrate" in path:
            return "migration"
        elif "/oracle/" in path or "/mssql/" in path:
            if "stored-procedures" in path:
                return "stored_procedures"
            return "schema_fetch"
        elif "/ddl/" in path:
            return "ddl_retrieval"
        elif "/health" in path or "/running-apis" in path:
            return "health_check"
        elif "/complexity" in path or "/migration_complexity" in path:
            return "complexity_analysis"
        else:
            return "default"
    
    async def check_rate_limit(self, request: Request) -> None:
        """
        Check if request is within rate limit
        """
        client_ip = request.client.host
        endpoint_type = self._get_endpoint_type(request.url.path)
        max_requests, time_window = self.limits[endpoint_type]
        
        async with self.lock:
            current_time = time.time()
            
            if endpoint_type not in self.clients[client_ip]:
                self.clients[client_ip][endpoint_type] = (max_requests, current_time)
                return
            
            tokens, last_update = self.clients[client_ip][endpoint_type]
            
            time_passed = current_time - last_update
            tokens_to_add = (time_passed / time_window) * max_requests
            tokens = min(max_requests, tokens + tokens_to_add)
            
            if tokens < 1:
                retry_after = int((1 - tokens) * (time_window / max_requests))
                logger.warning(f"🚫 Rate limit hit for {client_ip} on {endpoint_type}. Retry in {retry_after}s")
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={
                        "error": "Rate limit exceeded",
                        "endpoint_type": endpoint_type,
                        "retry_after": retry_after,
                        "message": "Too many requests. Internal polling whitelisting active."
                    },
                    headers={"Retry-After": str(retry_after)}
                )
            
            tokens -= 1
            self.clients[client_ip][endpoint_type] = (tokens, current_time)

    async def cleanup_old_entries(self):
        """Periodically cleanup old client entries"""
        while True:
            await asyncio.sleep(300)
            async with self.lock:
                current_time = time.time()
                clients_to_remove = []
                for client_ip, endpoints in self.clients.items():
                    endpoints_to_remove = [et for et, (t, lu) in endpoints.items() if current_time - lu > 600]
                    for et in endpoints_to_remove:
                        del endpoints[et]
                    if not endpoints:
                        clients_to_remove.append(client_ip)
                for ci in clients_to_remove:
                    del self.clients[ci]

# Global rate limiter instance
rate_limiter = RateLimiter()

async def rate_limit_middleware(request: Request, call_next):
    """
    Middleware function with CRITICAL BYPASS for migration stability
    """
    path = request.url.path
    client_ip = request.client.host

    # ✅ 1. WHITELIST: Bypass for critical status polling to prevent 500 errors
    if "/audit-status" in path or "/progress" in path or path in ["/", "/health", "/docs"]:
        return await call_next(request)
    
    # ✅ 2. LOCAL BYPASS: Never limit internal traffic
    if client_ip in ["127.0.0.1", "localhost", "::1"]:
        return await call_next(request)

    # 3. Check rate limit with proper Exception Handling
    try:
        await rate_limiter.check_rate_limit(request)
    except HTTPException as e:
        # ✅ FIX: Return JSONResponse instead of raising to prevent ASGI crash
        return JSONResponse(
            status_code=e.status_code,
            content=e.detail,
            headers=e.headers
        )
    except Exception as e:
        logger.error(f"Rate limiter unexpected error: {e}")
        return await call_next(request) # Fail open for safety
    
    # 4. Process request and add headers
    response = await call_next(request)
    
    try:
        endpoint_type = rate_limiter._get_endpoint_type(path)
        max_requests, time_window = rate_limiter.limits[endpoint_type]
        response.headers["X-RateLimit-Limit"] = str(max_requests)
    except:
        pass
    
    return response