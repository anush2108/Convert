# config/performance_config.py

import multiprocessing
import psutil
import os
from typing import Dict, Any
import logging

logger = logging.getLogger(__name__)

def get_system_resources() -> Dict[str, int]:
    """✅ BULLETPROOF: Get system resources for smart configuration"""
    try:
        cpu_count = multiprocessing.cpu_count()
        memory_gb = psutil.virtual_memory().total // (1024**3)
        
        return {
            "cpu_cores": cpu_count,
            "memory_gb": memory_gb,
            "recommended_threads": min(cpu_count * 2, 16),  # Conservative for production
            "recommended_batch_size": min(10000 if memory_gb >= 8 else 5000, 25000)
        }
    except Exception as e:
        logger.warning(f"Could not detect system resources: {e}, using defaults")
        return {
            "cpu_cores": 4,
            "memory_gb": 8,
            "recommended_threads": 8,
            "recommended_batch_size": 5000
        }

# ✅ PRODUCTION-SAFE: Configuration for standard MAXIMO migrations
STANDARD_CONFIG = {
    "batch_size": 2000,
    "max_threads": 20,
    "max_connections": 10,
    "connection_timeout": 60,
    "retry_attempts": 3,
    "retry_delay": 5,
    "enable_monitoring": True,
    "log_progress_interval": 1000,  # Log every 1000 rows
    "memory_optimization": True,
    "connection_pool_enabled": False  # Disabled for standard mode
}

# ✅ HIGH-PERFORMANCE: For your 6GB+ MAXIMO table migrations
HIGH_PERFORMANCE_CONFIG = {
    "batch_size": 5000,  # Conservative for production
    "max_threads": min(get_system_resources()["recommended_threads"], 12),  # Max 12 threads
    "max_connections": min(get_system_resources()["recommended_threads"] * 2, 20),  # Max 20 connections
    "connection_timeout": 300,  # 5 minutes
    "retry_attempts": 5,
    "retry_delay": 2,
    "enable_monitoring": True,
    "log_progress_interval": 2500,  # Log every 2500 rows
    "parallel_batch_processing": True,
    "connection_pool_enabled": True,
    "memory_optimization": True,
    "enable_statistics": True
}

def get_migration_config(performance_mode: str = "standard") -> Dict[str, Any]:
    """
    ✅ BULLETPROOF: Get configuration optimized for your MAXIMO migrations
    
    Args:
        performance_mode: "standard" or "high_performance"
    
    Returns:
        Configuration dictionary
    """
    try:
        if performance_mode.lower() == "high_performance":
            config = HIGH_PERFORMANCE_CONFIG.copy()
            
            # ✅ SAFETY: Environment variable overrides with bounds checking
            config["batch_size"] = max(1000, min(int(os.getenv("HP_BATCH_SIZE", config["batch_size"])), 25000))
            config["max_threads"] = max(1, min(int(os.getenv("HP_MAX_THREADS", config["max_threads"])), 16))
            
            logger.info(f"Using HIGH PERFORMANCE config: {config['max_threads']} threads, {config['batch_size']} batch size")
            return config
        else:
            config = STANDARD_CONFIG.copy()
            logger.info(f"Using STANDARD config: {config['max_threads']} threads, {config['batch_size']} batch size")
            return config
            
    except Exception as e:
        logger.error(f"Error getting migration config: {e}, using standard config")
        return STANDARD_CONFIG.copy()

# ✅ SAFETY: Conservative resource limits for production MAXIMO migrations
RESOURCE_LIMITS = {
    "max_memory_usage_percent": 70,  # Conservative for production systems
    "max_cpu_usage_percent": 80,
    "max_concurrent_batches": 50,   # Reasonable for selective migrations
    "max_batch_size": 25000,        # Conservative hard limit
    "max_threads": 16,              # Conservative thread limit
    "max_connections": 25,          # Conservative connection limit
    "min_batch_size": 100,          # Minimum viable batch size
    "min_threads": 1                # Minimum thread count
}

def validate_config(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    ✅ BULLETPROOF: Validate and enforce safe limits for production environment
    """
    try:
        validated = config.copy()
        
        # Enforce conservative limits for MAXIMO production migrations
        validated["batch_size"] = max(
            RESOURCE_LIMITS["min_batch_size"], 
            min(validated["batch_size"], RESOURCE_LIMITS["max_batch_size"])
        )
        validated["max_threads"] = max(
            RESOURCE_LIMITS["min_threads"],
            min(validated["max_threads"], RESOURCE_LIMITS["max_threads"])
        )
        validated["max_connections"] = min(
            validated.get("max_connections", 10), 
            RESOURCE_LIMITS["max_connections"]
        )
        
        # Ensure connections >= threads for proper resource allocation
        if validated.get("max_connections", 0) < validated["max_threads"]:
            validated["max_connections"] = validated["max_threads"] + 2
        
        # Ensure retry settings are reasonable
        validated["retry_attempts"] = max(1, min(validated.get("retry_attempts", 3), 10))
        validated["retry_delay"] = max(1, min(validated.get("retry_delay", 5), 30))
        
        logger.info(f"✅ Validated config: {validated['max_threads']} threads, {validated['batch_size']} batch size, "
                   f"{validated['max_connections']} max connections")
        
        return validated
        
    except Exception as e:
        logger.error(f"Error validating config: {e}, using safe defaults")
        return STANDARD_CONFIG.copy()

def get_performance_recommendations() -> Dict[str, Any]:
    """
    ✅ UTILITY: Get performance recommendations based on system resources
    """
    try:
        resources = get_system_resources()
        
        if resources["memory_gb"] >= 16 and resources["cpu_cores"] >= 8:
            return {
                "recommended_mode": "high_performance",
                "batch_size": 10000,
                "max_threads": min(12, resources["cpu_cores"]),
                "reason": "High-spec system detected"
            }
        elif resources["memory_gb"] >= 8 and resources["cpu_cores"] >= 4:
            return {
                "recommended_mode": "high_performance",
                "batch_size": 5000,
                "max_threads": min(8, resources["cpu_cores"]),
                "reason": "Medium-spec system detected"
            }
        else:
            return {
                "recommended_mode": "standard",
                "batch_size": 2000,
                "max_threads": min(5, resources["cpu_cores"]),
                "reason": "Conservative settings for lower-spec system"
            }
            
    except Exception as e:
        logger.error(f"Error getting performance recommendations: {e}")
        return {
            "recommended_mode": "standard",
            "batch_size": 2000,
            "max_threads": 3,
            "reason": "Safe defaults due to error"
        }
