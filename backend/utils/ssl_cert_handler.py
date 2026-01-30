# utils/ssl_cert_handler.py
"""
Centralized SSL Certificate Handler for DB2 Connections
Ensures ALL DB2 connections use certificates from CouchDB when SSL is enabled.
"""

import os
import tempfile
import logging
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)

# Global temp certificate path for single DB2 target
_TEMP_CERT_PATH = os.path.join(tempfile.gettempdir(), "db2_ssl_cert.pem")


def prepare_ssl_certificate(target_creds: Dict) -> Optional[str]:
    """
    Prepare SSL certificate for DB2 connection.
    
    Args:
        target_creds: Target credentials dictionary from CouchDB
        
    Returns:
        Path to temporary certificate file if SSL is enabled, None otherwise
        
    Raises:
        ValueError: If SSL is enabled but certificate is missing or invalid
    """
    security = target_creds.get('security', '').upper()
    
    # If not SSL, no certificate needed
    if security != 'SSL':
        return None
    
    # SSL is enabled - certificate is REQUIRED
    ssl_cert = target_creds.get('ssl_cert')
    
    if not ssl_cert:
        error_msg = "SSL enabled but no ssl_cert found in credentials"
        logger.error(f"❌ {error_msg}")
        raise ValueError(error_msg)
    
    if not isinstance(ssl_cert, dict):
        error_msg = f"ssl_cert must be a dict, got {type(ssl_cert)}"
        logger.error(f"❌ {error_msg}")
        raise ValueError(error_msg)
    
    cert_content = ssl_cert.get('content')
    cert_filename = ssl_cert.get('filename', 'unknown.pem')
    
    if not cert_content:
        error_msg = "SSL enabled but ssl_cert.content is empty"
        logger.error(f"❌ {error_msg}")
        raise ValueError(error_msg)
    
    # Write certificate content to temp file
    try:
        with open(_TEMP_CERT_PATH, 'w') as f:
            f.write(cert_content)
        logger.info(f"📜 SSL certificate written: {cert_filename} -> {_TEMP_CERT_PATH}")
        return _TEMP_CERT_PATH
    except Exception as e:
        error_msg = f"Failed to write SSL certificate to {_TEMP_CERT_PATH}: {e}"
        logger.error(f"❌ {error_msg}")
        raise ValueError(error_msg)


def cleanup_ssl_certificate():
    """
    Clean up temporary SSL certificate file.
    Safe to call even if file doesn't exist.
    """
    if os.path.exists(_TEMP_CERT_PATH):
        try:
            os.remove(_TEMP_CERT_PATH)
            logger.debug(f"🗑️ Cleaned up SSL certificate: {_TEMP_CERT_PATH}")
        except Exception as e:
            logger.warning(f"⚠️ Could not clean up SSL certificate: {e}")


def get_db2_connection_params(target_creds: Dict) -> Tuple[Dict, Optional[str]]:
    """
    Get DB2 connection parameters with SSL certificate handling.
    
    Args:
        target_creds: Target credentials dictionary from CouchDB
        
    Returns:
        Tuple of (connection_params, ssl_cert_path)
        
    Raises:
        ValueError: If SSL is enabled but certificate is missing or invalid
    """
    # Prepare SSL certificate if needed
    ssl_cert_path = prepare_ssl_certificate(target_creds)
    
    # Build connection parameters
    conn_params = {
        'host': target_creds['host'],
        'port': target_creds['port'],
        'username': target_creds['username'],
        'password': target_creds['password'],
        'database': target_creds['database'],
        'security': target_creds.get('security'),
        'ssl_cert_path': ssl_cert_path
    }
    
    return conn_params, ssl_cert_path


def validate_ssl_configuration(target_creds: Dict) -> None:
    """
    Validate SSL configuration in target credentials.
    
    Args:
        target_creds: Target credentials dictionary
        
    Raises:
        ValueError: If SSL configuration is invalid
    """
    security = target_creds.get('security', '').upper()
    
    if security == 'SSL':
        ssl_cert = target_creds.get('ssl_cert')
        
        if not ssl_cert:
            raise ValueError("SSL enabled but ssl_cert is missing from credentials")
        
        if not isinstance(ssl_cert, dict):
            raise ValueError(f"ssl_cert must be a dict, got {type(ssl_cert)}")
        
        if not ssl_cert.get('content'):
            raise ValueError("SSL enabled but ssl_cert.content is empty")
        
        if not ssl_cert.get('filename'):
            raise ValueError("SSL enabled but ssl_cert.filename is missing")
        
        logger.info(f"✅ SSL configuration valid: {ssl_cert['filename']}")

# Made with Bob
