# services/complexity_services/watsonx_complexity.py
"""
WatsonX Complexity Prediction Service

This service handles complexity prediction using WatsonX Llama model.
It receives database metrics from existing Oracle/MSSQL services and
returns complexity predictions based on CSV training data.
"""
import logging
import pandas as pd
import json
import pickle
import os
from typing import Dict, Any, List, Optional
import requests
from fastapi import HTTPException

# Load environment variables
from dotenv import load_dotenv
load_dotenv()

# WatsonX Configuration - Load from environment variables
WATSONX_URL = os.environ.get("WATSONX_URL")
WATSONX_API_KEY = os.environ.get("WATSONX_API_KEY")
WATSONX_PROJECT_ID = os.environ.get("WATSONX_PROJECT_ID")
WATSONX_MODEL_ID = os.environ.get("WATSONX_MODEL_ID")

# Set up logger
logger = logging.getLogger(__name__)

class WatsonXComplexityError(Exception):
    """Custom exception for WatsonX complexity prediction errors"""
    pass

class WatsonXComplexityPredictor:
    """
    WatsonX-based complexity predictor that uses CSV training data
    to make accurate complexity predictions via few-shot learning.
    """

    def __init__(self, csv_file_path: str = "complexity_labeled_data_no_commlog.csv"):
        self.csv_file_path = csv_file_path
        self.training_examples = []
        self.is_trained = False
        self.model_cache_path = "watsonx_complexity_model.pkl"

    def load_training_data(self) -> bool:
        """
        Load and process training data from CSV file.
        Converts 'Medium Complexity' -> 'Medium' format.

        Returns:
            bool: True if training data loaded successfully
        """
        try:
            # Search for CSV in multiple possible locations
            possible_paths = [
                self.csv_file_path,
                f"services/complexity_services/{self.csv_file_path}",
                f"backend/services/complexity_services/{self.csv_file_path}",
                f"complexity_services/{self.csv_file_path}"
            ]

            csv_path = None
            for path in possible_paths:
                if os.path.exists(path):
                    csv_path = path
                    logger.info(f"Found CSV training data at: {csv_path}")
                    break

            if not csv_path:
                logger.error(f"CSV file not found. Searched in: {possible_paths}")
                return False

            # Load CSV data
            df = pd.read_csv(csv_path)
            logger.info(f"Loaded training data: {df.shape[0]} rows, {df.shape[1]} columns")
            logger.info(f"CSV columns: {list(df.columns)}")

            # Process training examples
            self.training_examples = []
            for _, row in df.iterrows():
                # Extract and clean complexity level
                complexity_raw = str(row.get("complexity", "Medium Complexity")).strip()
                complexity_level = complexity_raw.replace(" Complexity", "").strip()

                # Create training example matching your data structure
                example = {
                    "data_volume_gb": float(row.get("data_volume_gb", 0)),
                    "num_tables": int(row.get("num_tables", 0)),
                    "workorder_records": int(row.get("workorder_records", 0)),
                    "num_indexes": int(row.get("num_indexes", 0)),
                    "blobclob_records": int(row.get("blobclob_records", 0)),
                    "complexity_level": complexity_level
                }
                self.training_examples.append(example)

            self.is_trained = True
            logger.info(f"Processed {len(self.training_examples)} training examples")

            # Log sample of training data for verification
            if self.training_examples:
                sample = self.training_examples[0]
                logger.info(f"Sample training example: {sample}")

            # Cache processed training data
            self.save_model()
            return True

        except Exception as e:
            logger.error(f"Error loading training data: {e}")
            return False

    def save_model(self) -> None:
        """Save processed training data to pickle file for faster loading."""
        try:
            model_data = {
                "training_examples": self.training_examples,
                "is_trained": self.is_trained,
                "model_version": "1.0.0",
                "csv_source": self.csv_file_path,
                "example_count": len(self.training_examples)
            }

            with open(self.model_cache_path, 'wb') as f:
                pickle.dump(model_data, f)
            logger.info(f"Training model cached to: {self.model_cache_path}")

        except Exception as e:
            logger.warning(f"Could not cache model: {e}")

    def load_model(self) -> bool:
        """Load cached training data from pickle file."""
        try:
            if not os.path.exists(self.model_cache_path):
                return False

            with open(self.model_cache_path, 'rb') as f:
                model_data = pickle.load(f)

            self.training_examples = model_data.get("training_examples", [])
            self.is_trained = model_data.get("is_trained", False)

            logger.info(f"Loaded cached model: {len(self.training_examples)} examples")
            return True

        except Exception as e:
            logger.warning(f"Could not load cached model: {e}")
            return False

    def get_similar_examples(self, input_metrics: Dict[str, Any], num_examples: int = 5) -> List[Dict]:
        """
        Find most similar training examples using weighted distance calculation.

        Args:
            input_metrics: Database metrics to match against
            num_examples: Number of similar examples to return

        Returns:
            List of most similar training examples
        """
        if not self.training_examples:
            logger.warning("No training examples available for similarity matching")
            return []

        # Weighted factors for different metrics (tuned for database complexity)
        weight_factors = {
            "data_volume_gb": 0.35,      # Data volume is most critical
            "num_tables": 0.20,          # Table count is important
            "workorder_records": 0.20,   # Record count indicates data complexity  
            "num_indexes": 0.15,         # Index complexity matters
            "blobclob_records": 0.10     # BLOB/CLOB adds complexity
        }

        similarities = []

        for example in self.training_examples:
            total_distance = 0

            for metric, weight in weight_factors.items():
                if metric in input_metrics:
                    input_val = float(input_metrics.get(metric, 0))
                    example_val = float(example.get(metric, 0))

                    # Normalize by maximum value to handle different scales
                    max_val = max(input_val, example_val, 1.0)  # Avoid division by zero
                    normalized_distance = abs(input_val - example_val) / max_val
                    total_distance += normalized_distance * weight

            similarities.append((total_distance, example))

        # Sort by similarity (lowest distance = most similar)
        similarities.sort(key=lambda x: x[0])

        # Return top N most similar examples
        similar_examples = [example for _, example in similarities[:num_examples]]

        logger.debug(f"Found {len(similar_examples)} similar examples for prediction")
        return similar_examples

    def create_llama_prompt(self, input_metrics: Dict[str, Any]) -> str:
        """
        Create few-shot learning prompt for WatsonX Llama model.

        Args:
            input_metrics: Database metrics for prediction

        Returns:
            Formatted prompt string for LLM
        """
        similar_examples = self.get_similar_examples(input_metrics, 5)

        # Start with clear instructions
        prompt = """You are an expert database migration complexity analyst. Analyze the database metrics and predict migration complexity.

Available complexity levels: Low, Medium, High

Training Examples from historical migrations:
"""

        # Add similar examples for context
        for i, example in enumerate(similar_examples, 1):
            prompt += f"""
Example {i}:
• Data Volume: {example['data_volume_gb']:.1f} GB
• Tables: {example['num_tables']:,}
• WorkOrder Records: {example['workorder_records']:,}
• Indexes: {example['num_indexes']:,}
• BLOB/CLOB Records: {example['blobclob_records']:,}
→ Complexity: {example['complexity_level']}
"""

        # Add the current case to predict
        prompt += f"""

NEW CASE TO ANALYZE:
• Data Volume: {input_metrics['data_volume_gb']:.1f} GB
• Tables: {input_metrics['num_tables']:,}
• WorkOrder Records: {input_metrics['workorder_records']:,}
• Indexes: {input_metrics['num_indexes']:,}
• BLOB/CLOB Records: {input_metrics['blobclob_records']:,}

Based on the training examples above, the migration complexity level is: """

        return prompt

    def predict_complexity(self, input_metrics: Dict[str, Any]) -> Dict[str, Any]:
        """
        Predict complexity level using WatsonX Llama model with few-shot learning.

        Args:
            input_metrics: Database metrics from Oracle/MSSQL services

        Returns:
            Dictionary containing prediction results
        """
        try:
            # Ensure training data is loaded
            if not self.is_trained:
                if not self.load_model():
                    if not self.load_training_data():
                        raise WatsonXComplexityError("No training data available for predictions")

            # Create few-shot prompt
            prompt = self.create_llama_prompt(input_metrics)
            logger.debug(f"Generated prompt length: {len(prompt)} characters")

            # Get prediction from WatsonX
            api_response = self.call_watsonx_api(prompt)

            # Parse and validate response
            complexity_level = api_response.get("complexity_level", "Medium")
            confidence_score = api_response.get("confidence", 0.85)

            # Build result
            result = {
                "complexity_level": complexity_level,
                "confidence_score": confidence_score,
                "model_type": "watsonx_llama",
                "model_id": WATSONX_MODEL_ID,
                "similar_examples_count": len(self.get_similar_examples(input_metrics, 5)),
                "total_training_examples": len(self.training_examples),
                "raw_llm_response": api_response.get("raw_response", "")
            }

            logger.info(f"Complexity prediction: {complexity_level} (confidence: {confidence_score:.2f})")
            return result

        except Exception as e:
            logger.error(f"Complexity prediction failed: {e}")
            raise WatsonXComplexityError(f"Prediction error: {e}")

    def call_watsonx_api(self, prompt: str) -> Dict[str, Any]:
        """
        Call WatsonX API with proper IAM Bearer token authentication using environment variables.

        Args:
            prompt: Few-shot learning prompt

        Returns:
            Parsed API response
        """
        try:
            # ✅ Validate environment variables
            if not WATSONX_API_KEY:
                raise WatsonXComplexityError(
                    "WATSONX_API_KEY environment variable not set. "
                    "Please add WATSONX_API_KEY to your .env file."
                )
            if not WATSONX_PROJECT_ID:
                raise WatsonXComplexityError(
                    "WATSONX_PROJECT_ID environment variable not set. "
                    "Please add WATSONX_PROJECT_ID to your .env file."
                )

            # Step 1: Generate IAM Bearer token from API key
            logger.debug("Generating IAM Bearer token from API key")
            token_url = "https://iam.cloud.ibm.com/identity/token"
            token_headers = {
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json"
            }
            token_data = {
                "grant_type": "urn:ibm:params:oauth:grant-type:apikey",
                "apikey": WATSONX_API_KEY
            }

            token_response = requests.post(token_url, headers=token_headers, data=token_data, timeout=30)
            token_response.raise_for_status()

            token_result = token_response.json()
            access_token = token_result.get("access_token")

            if not access_token:
                raise WatsonXComplexityError("Failed to generate IAM access token from API key")

            logger.debug("Successfully generated IAM Bearer token")

            # Step 2: Call WatsonX API with Bearer token
            url = f"{WATSONX_URL}/ml/v1/text/generation?version=2023-05-29"
            headers = {
                "Accept": "application/json", 
                "Content-Type": "application/json",
                "Authorization": f"Bearer {access_token}"
            }

            # Optimized parameters for complexity prediction
            payload = {
                "input": prompt,
                "parameters": {
                    "decoding_method": "greedy",  # Deterministic output
                    "max_new_tokens": 15,        # Short response expected
                    "temperature": 0.1,          # Low temperature for consistency
                    "stop_sequences": ["\n", ".", "Explanation", "Because"]  # Stop at prediction
                },
                "model_id": WATSONX_MODEL_ID,
                "project_id": WATSONX_PROJECT_ID
            }

            logger.debug("Calling WatsonX API with Bearer token authentication")

            # Make API call
            response = requests.post(url, json=payload, headers=headers, timeout=60)
            response.raise_for_status()

            # Parse response
            result = response.json()
            generated_text = result.get("results", [{}])[0].get("generated_text", "").strip()

            logger.info(f"WatsonX response: '{generated_text}'")

            # Parse complexity level and calculate confidence
            complexity_level = self.parse_complexity_response(generated_text)
            confidence = self.calculate_confidence(generated_text, complexity_level)

            return {
                "complexity_level": complexity_level,
                "confidence": confidence,
                "raw_response": generated_text
            }

        except requests.exceptions.RequestException as e:
            logger.error(f"WatsonX API request failed: {e}")
            raise WatsonXComplexityError(f"API call failed: {e}")
        except Exception as e:
            logger.error(f"WatsonX API error: {e}")
            raise WatsonXComplexityError(f"API error: {e}")

    def parse_complexity_response(self, response_text: str) -> str:
        """
        Parse complexity level from LLM response.

        Args:
            response_text: Raw text from Llama model

        Returns:
            Parsed complexity level (Low/Medium/High)
        """
        text = response_text.upper().strip()

        # Check for complexity levels in order of specificity
        if "HIGH" in text:
            return "High"
        elif "LOW" in text:
            return "Low"
        elif "MEDIUM" in text:
            return "Medium"
        else:
            # Default fallback
            logger.warning(f"Could not parse complexity from: '{response_text}', defaulting to Medium")
            return "Medium"

    def calculate_confidence(self, response_text: str, parsed_level: str) -> float:
        """
        Calculate confidence score based on response clarity.

        Args:
            response_text: Raw LLM response
            parsed_level: Parsed complexity level

        Returns:
            Confidence score between 0.0 and 1.0
        """
        text = response_text.lower().strip()

        # High confidence if response clearly contains the complexity level
        if parsed_level.lower() in text and len(text) <= 20:
            return 0.95

        # Medium-high confidence for clear responses
        complexity_words = ["high", "medium", "low", "complexity"]
        if any(word in text for word in complexity_words):
            return 0.85

        # Lower confidence for ambiguous responses
        return 0.70

# Global predictor instance (singleton pattern)
complexity_predictor = WatsonXComplexityPredictor()

def initialize_predictor() -> bool:
    """
    Initialize the complexity predictor with training data.
    Call this once at application startup.

    Returns:
        bool: True if initialized successfully
    """
    try:
        global complexity_predictor

        # ✅ Check environment variables early
        missing_vars = []
        if not WATSONX_API_KEY:
            missing_vars.append("WATSONX_API_KEY")
        if not WATSONX_PROJECT_ID:
            missing_vars.append("WATSONX_PROJECT_ID")
        
        if missing_vars:
            logger.error(f"Missing required environment variables: {missing_vars}")
            logger.error("Please add these variables to your .env file")
            return False

        # Try loading from cache first
        if complexity_predictor.load_model():
            logger.info("Complexity predictor loaded from cache")
            return True

        # Load from CSV if no cache available
        if complexity_predictor.load_training_data():
            logger.info("Complexity predictor initialized from CSV")
            return True

        logger.error("Failed to initialize complexity predictor")
        return False

    except Exception as e:
        logger.error(f"Error initializing complexity predictor: {e}")
        return False

def predict_database_complexity(database_metrics: Dict[str, Any]) -> Dict[str, Any]:
    """
    Main function to predict database migration complexity.

    Args:
        database_metrics: Metrics from Oracle/MSSQL services containing:
            - data_volume_gb: Data volume in GB
            - num_tables: Number of tables  
            - workorder_records: WorkOrder records count
            - num_indexes: Number of indexes
            - blobclob_records: BLOB/CLOB records count

    Returns:
        Dictionary with prediction results

    Raises:
        WatsonXComplexityError: If prediction fails
    """
    try:
        # Ensure predictor is initialized
        if not complexity_predictor.is_trained:
            if not initialize_predictor():
                raise WatsonXComplexityError("Complexity predictor not initialized")

        # Validate input metrics
        required_fields = ["data_volume_gb", "num_tables", "workorder_records", 
                          "num_indexes", "blobclob_records"]

        for field in required_fields:
            if field not in database_metrics:
                raise WatsonXComplexityError(f"Missing required field: {field}")

            # Convert to appropriate numeric type
            try:
                if field == "data_volume_gb":
                    database_metrics[field] = float(database_metrics[field])
                else:
                    database_metrics[field] = int(database_metrics[field])
            except (ValueError, TypeError):
                raise WatsonXComplexityError(f"Invalid value for {field}: {database_metrics[field]}")

        # Make prediction
        logger.info(f"Predicting complexity for metrics: {database_metrics}")
        result = complexity_predictor.predict_complexity(database_metrics)

        # Add input metrics to result for reference
        result["input_metrics"] = database_metrics
        result["prediction_timestamp"] = "2025-10-07T18:15:00Z"

        return result

    except Exception as e:
        logger.error(f"Database complexity prediction failed: {e}")
        raise WatsonXComplexityError(f"Prediction failed: {e}")

def get_predictor_status() -> Dict[str, Any]:
    """
    Get current status of the complexity predictor.

    Returns:
        Dictionary with predictor status information
    """
    # ✅ Check if environment variables are configured
    env_configured = bool(WATSONX_API_KEY and WATSONX_PROJECT_ID)
    
    return {
        "is_trained": complexity_predictor.is_trained,
        "training_examples_count": len(complexity_predictor.training_examples),
        "csv_file_path": complexity_predictor.csv_file_path,
        "cache_file_exists": os.path.exists(complexity_predictor.model_cache_path),
        "watsonx_model_id": WATSONX_MODEL_ID,
        "watsonx_url": WATSONX_URL,
        "watsonx_project_id": WATSONX_PROJECT_ID[:8] + "..." if WATSONX_PROJECT_ID else "Not configured",  # Masked for security
        "watsonx_configured": env_configured,
        "environment_variables": {
            "WATSONX_URL": "✅ Set" if WATSONX_URL else "❌ Missing",
            "WATSONX_API_KEY": "✅ Set" if WATSONX_API_KEY else "❌ Missing",
            "WATSONX_PROJECT_ID": "✅ Set" if WATSONX_PROJECT_ID else "❌ Missing",
            "WATSONX_MODEL_ID": "✅ Set" if WATSONX_MODEL_ID else "❌ Missing"
        }
    }

def retrain_predictor() -> bool:
    """
    Force retrain the predictor from CSV data.

    Returns:
        bool: True if retrained successfully
    """
    try:
        global complexity_predictor
        complexity_predictor.is_trained = False
        complexity_predictor.training_examples = []

        return complexity_predictor.load_training_data()

    except Exception as e:
        logger.error(f"Error retraining predictor: {e}")
        return False
