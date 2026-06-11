import os
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# ==================== BOT CONFIGURATION ====================

# Bot Token
BOT_TOKEN = os.getenv("BOT_TOKEN")

# Group and Channel IDs
MONITORING_GROUP_ID = int(os.getenv("MONITORING_GROUP_ID", "0"))

# NEW: Default hardcoded target for all videos (universal forward)
DEFAULT_TARGET_ID = int(os.getenv("DEFAULT_TARGET_ID", "0"))
DEFAULT_TARGET_TYPE = os.getenv("DEFAULT_TARGET_TYPE", "channel")
DEFAULT_TOPIC_ID = os.getenv("DEFAULT_TOPIC_ID")

# NEW: Notification channel for errors and alerts
NOTIFICATION_CHANNEL_ID = int(os.getenv("NOTIFICATION_CHANNEL_ID", "0"))

# Authorized Users (parse comma-separated string to list of integers)
AUTHORIZED_USERS_STR = os.getenv("AUTHORIZED_USERS", "")
AUTHORIZED_USERS = [int(uid.strip()) for uid in AUTHORIZED_USERS_STR.split(",") if uid.strip()]

# MongoDB Configuration
MONGO_URI = os.getenv("MONGO_URI")
DB_NAME = os.getenv("DB_NAME", "telegram_bot")
RULES_COLLECTION = os.getenv("RULES_COLLECTION", "forwarding_rules")
BULK_SETS_COLLECTION = os.getenv("BULK_SETS_COLLECTION", "bulk_rule_sets")  # NEW
FORWARDED_COLLECTION = os.getenv("FORWARDED_COLLECTION", "forwarded_videos")

# Logging Level
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

# Bot Commands for / autocomplete (UPDATED)
BOT_COMMANDS = [
    ("start", "Start the bot"),
    ("help", "Show help guide"),
    ("add_rule", "Add forwarding rule - Usage: /add_rule <serial> <quality> <target_id> [target_type]"),
    ("list_rules", "View all active rules"),
    ("delete_rule", "Delete a rule - Usage: /delete_rule <rule_id>"),
    ("bulk_add", "Add bulk rules via file upload"),
    ("bulk_list", "List all bulk rule sets"),
    ("bulk_view", "View/download a bulk set - Usage: /bulk_view <set_name>"),
    ("bulk_delete", "Delete a bulk set - Usage: /bulk_delete <set_name>"),
    ("stats", "View bot statistics"),
    ("teach", "Teach bot about undetected video")
]

# Channel ID display duration in seconds
CHANNEL_ID_DISPLAY_DURATION = 60

# Database Retry Configuration
DB_MAX_RETRIES = 3
DB_RETRY_DELAY = 2  # seconds
DB_RETRY_BACKOFF = 2  # exponential backoff multiplier

# Health Check Configuration
HEALTH_CHECK_INTERVAL = 300  # 5 minutes in seconds

# NEW: Valid target types
VALID_TARGET_TYPES = ["channel", "group", "supergroup", "topic"]

# NEW: Valid quality formats
VALID_QUALITIES = ["360p", "480p", "720p", "1080p", "1440p", "2160p", "4k"]

# ==================== VALIDATION ====================

def validate_config():
    """Validate required environment variables"""
    errors = []
    
    if not BOT_TOKEN:
        errors.append("❌ BOT_TOKEN is missing")
    
    if not MONITORING_GROUP_ID or MONITORING_GROUP_ID == 0:
        errors.append("❌ MONITORING_GROUP_ID is missing or invalid")
    
    if not DEFAULT_TARGET_ID or DEFAULT_TARGET_ID == 0:
        errors.append("❌ DEFAULT_TARGET_ID is missing or invalid")
    
    if DEFAULT_TARGET_TYPE not in VALID_TARGET_TYPES:
        errors.append(f"❌ DEFAULT_TARGET_TYPE must be one of: {', '.join(VALID_TARGET_TYPES)}")
    
    # NEW: Notification channel validation
    if not NOTIFICATION_CHANNEL_ID or NOTIFICATION_CHANNEL_ID == 0:
        errors.append("❌ NOTIFICATION_CHANNEL_ID is missing or invalid")
    
    if not AUTHORIZED_USERS:
        errors.append("❌ AUTHORIZED_USERS is missing or empty")
    
    if not MONGO_URI:
        errors.append("❌ MONGO_URI is missing")
    
    if errors:
        print("\n🔴 Configuration Error:\n")
        for error in errors:
            print(error)
        print("\n💡 Check your .env file and ensure all required variables are set.\n")
        return False
    
    return True


# Validate on import
if not validate_config():
    raise ValueError("Configuration validation failed. Check .env file.")