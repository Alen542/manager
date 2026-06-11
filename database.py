from pymongo import MongoClient, ASCENDING, ReadPreference
from pymongo.errors import DuplicateKeyError, ConnectionFailure, ServerSelectionTimeoutError
import logging
import time
from datetime import datetime, timedelta
from config import (
    MONGO_URI, 
    DB_NAME, 
    RULES_COLLECTION,
    BULK_SETS_COLLECTION,
    FORWARDED_COLLECTION,
    DB_MAX_RETRIES,
    DB_RETRY_DELAY,
    DB_RETRY_BACKOFF
)

logger = logging.getLogger(__name__)


class Database:
    def __init__(self):
        """Initialize MongoDB connection and setup indexes"""
        try:
            # Configure MongoDB client with resilient settings
            self.client = MongoClient(
                MONGO_URI,
                serverSelectionTimeoutMS=10000,
                connectTimeoutMS=30000,
                socketTimeoutMS=30000,
                retryWrites=True,
                retryReads=True,
                maxPoolSize=50,
                minPoolSize=10,
                maxIdleTimeMS=60000
            )
            
            self.db = self.client[DB_NAME]
            self.rules = self.db[RULES_COLLECTION]
            self.bulk_sets = self.db[BULK_SETS_COLLECTION]
            self.forwarded = self.db[FORWARDED_COLLECTION]
            
            # Test connection with retry
            self._test_connection()
            
            # Create indexes
            self._setup_indexes()
            
            logger.info("✅ MongoDB connected successfully")
            
        except Exception as e:
            logger.error(f"❌ MongoDB connection failed: {e}")
            raise
    
    def _test_connection(self):
        """Test MongoDB connection with retry logic"""
        for attempt in range(DB_MAX_RETRIES):
            try:
                self.client.admin.command('ping')
                return True
            except Exception as e:
                if attempt < DB_MAX_RETRIES - 1:
                    wait_time = DB_RETRY_DELAY * (DB_RETRY_BACKOFF ** attempt)
                    logger.warning(f"Connection test failed, retrying in {wait_time}s... ({attempt+1}/{DB_MAX_RETRIES})")
                    time.sleep(wait_time)
                else:
                    raise e
    
    def _retry_operation(self, operation, operation_name="Database operation", allow_fallback=False):
        """
        Execute database operation with retry logic and exponential backoff
        
        Args:
            operation: Function to execute
            operation_name: Name for logging
            allow_fallback: If True, return None on failure instead of raising
        """
        for attempt in range(DB_MAX_RETRIES):
            try:
                return operation()
            except (ConnectionFailure, ServerSelectionTimeoutError) as e:
                if attempt < DB_MAX_RETRIES - 1:
                    wait_time = DB_RETRY_DELAY * (DB_RETRY_BACKOFF ** attempt)
                    logger.warning(f"{operation_name} failed, retrying in {wait_time}s... ({attempt+1}/{DB_MAX_RETRIES})")
                    time.sleep(wait_time)
                else:
                    logger.error(f"{operation_name} failed after {DB_MAX_RETRIES} attempts: {e}")
                    if allow_fallback:
                        return None
                    raise e
            except Exception as e:
                logger.error(f"{operation_name} error: {e}")
                if allow_fallback:
                    return None
                raise e
    
    def _setup_indexes(self):
        """Setup database indexes for optimization"""
        try:
            # Drop old index if exists (to avoid conflict)
            try:
                self.rules.drop_index("unique_serial_quality_target")
            except:
                pass  # Index doesn't exist, that's fine
            
            # UPDATED: Unique index NOW includes topic_id
            # This allows: same serial + quality + channel BUT different topics
            self.rules.create_index(
                [
                    ("serial_name", ASCENDING),
                    ("quality", ASCENDING),
                    ("target_id", ASCENDING),
                    ("target_type", ASCENDING),
                    ("topic_id", ASCENDING)  # THIS IS THE KEY CHANGE
                ],
                unique=True,
                name="unique_serial_quality_target_topic"
            )
            
            # Index for bulk sets (set_name must be unique)
            self.bulk_sets.create_index(
                [("set_name", ASCENDING)],
                unique=True,
                name="unique_set_name"
            )
            
            # Index for bulk set target lookup
            self.bulk_sets.create_index(
                [("target_id", ASCENDING)],
                name="idx_target_id"
            )
            
            # Index for forwarded videos
            self.forwarded.create_index(
                [("serial", ASCENDING), ("episode", ASCENDING), ("quality", ASCENDING)],
                unique=True,
                name="unique_video"
            )
            
            logger.info("✅ Database indexes created")
        except Exception as e:
            logger.warning(f"Index creation: {e}")
    
    def health_check(self):
        """Check database connection health"""
        try:
            self.client.admin.command('ping')
            return {"status": "healthy", "message": "Database connection OK"}
        except Exception as e:
            logger.error(f"Health check failed: {e}")
            return {"status": "unhealthy", "message": str(e)}
    
    # ==================== NORMAL RULE MANAGEMENT ====================
    
    def add_rule(self, serial_name, quality, target_id, target_type="channel", topic_id=None, added_by=None):
        """Add new forwarding rule with retry"""
        def _add():
            rule = {
                "serial_name": serial_name.lower(),
                "quality": quality.lower(),
                "target_id": int(target_id),
                "target_type": target_type.lower(),
                "topic_id": int(topic_id) if topic_id else None,  # Store None if not topic
                "added_by": added_by,
                "status": "active",
                "created_at": datetime.utcnow()
            }
            result = self.rules.insert_one(rule)
            return {"success": True, "rule_id": str(result.inserted_id)}
        
        try:
            return self._retry_operation(_add, "Add rule")
        except DuplicateKeyError:
            # UPDATED ERROR MESSAGE
            if topic_id:
                return {
                    "success": False, 
                    "error": f"Duplicate rule! This exact combination already exists:\nSerial: {serial_name}\nQuality: {quality}\nTopic ID: {topic_id}"
                }
            else:
                return {
                    "success": False, 
                    "error": f"Duplicate rule! This exact combination already exists:\nSerial: {serial_name}\nQuality: {quality}\nTarget: {target_id}"
                }
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def get_all_rules(self):
        """Get all active rules with retry and fallback"""
        def _get():
            collection_with_read_pref = self.rules.with_options(
                read_preference=ReadPreference.SECONDARY_PREFERRED
            )
            rules = list(collection_with_read_pref.find({"status": "active"}))
            return rules
        
        result = self._retry_operation(_get, "Get all rules", allow_fallback=True)
        return result if result is not None else []
    
    def delete_rule(self, rule_id):
        """Delete rule by ID with retry"""
        def _delete():
            from bson.objectid import ObjectId
            rule = self.rules.find_one({"_id": ObjectId(rule_id)})
            if not rule:
                return {"success": False, "error": "Rule not found"}
            
            self.rules.delete_one({"_id": ObjectId(rule_id)})
            return {
                "success": True,
                "deleted_rule": {
                    "serial": rule.get("serial_name"),
                    "quality": rule.get("quality"),
                    "target_id": rule.get("target_id"),
                    "target_type": rule.get("target_type")
                }
            }
        
        try:
            return self._retry_operation(_delete, "Delete rule")
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def find_matching_rules(self, serial_name, quality):
        """Find ALL matching rules for a serial+quality (UPDATED - returns list)"""
        def _find():
            collection_with_read_pref = self.rules.with_options(
                read_preference=ReadPreference.SECONDARY_PREFERRED
            )
            rules = list(collection_with_read_pref.find({
                "serial_name": serial_name.lower(),
                "quality": quality.lower(),
                "status": "active"
            }))
            return rules
        
        result = self._retry_operation(_find, "Find matching rules", allow_fallback=True)
        return result if result is not None else []
    
    # ==================== BULK RULE SETS MANAGEMENT ====================
    
    def add_bulk_set(self, set_name, target_id, target_type, serials, topic_id=None, added_by=None):
        """
        Add new bulk rule set
        
        Args:
            set_name: Unique name for the set
            target_id: Target channel/group ID
            target_type: Type of target (channel/group/supergroup/topic)
            serials: Dict like {"Kusum": ["720p", "1080p"], "Mithai": ["480p"]}
            topic_id: Optional topic ID
            added_by: User ID who created this
        """
        def _add():
            # Calculate totals
            total_serials = len(serials)
            total_rules = sum(len(qualities) for qualities in serials.values())
            
            bulk_set = {
                "set_name": set_name,
                "target_id": int(target_id),
                "target_type": target_type.lower(),
                "topic_id": int(topic_id) if topic_id else None,
                "serials": serials,
                "added_by": added_by,
                "created_at": datetime.utcnow(),
                "updated_at": datetime.utcnow(),
                "status": "active",
                "total_serials": total_serials,
                "total_rules": total_rules
            }
            
            result = self.bulk_sets.insert_one(bulk_set)
            return {"success": True, "set_id": str(result.inserted_id)}
        
        try:
            return self._retry_operation(_add, "Add bulk set")
        except DuplicateKeyError:
            return {"success": False, "error": f"Bulk set '{set_name}' already exists"}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def get_all_bulk_sets(self):
        """Get all active bulk rule sets"""
        def _get():
            collection_with_read_pref = self.bulk_sets.with_options(
                read_preference=ReadPreference.SECONDARY_PREFERRED
            )
            bulk_sets = list(collection_with_read_pref.find({"status": "active"}))
            return bulk_sets
        
        result = self._retry_operation(_get, "Get all bulk sets", allow_fallback=True)
        return result if result is not None else []
    
    def get_bulk_set_by_name(self, set_name):
        """Get a specific bulk set by name"""
        def _get():
            collection_with_read_pref = self.bulk_sets.with_options(
                read_preference=ReadPreference.SECONDARY_PREFERRED
            )
            bulk_set = collection_with_read_pref.find_one({
                "set_name": set_name,
                "status": "active"
            })
            return bulk_set
        
        return self._retry_operation(_get, "Get bulk set", allow_fallback=True)
    
    def delete_bulk_set(self, set_name):
        """Delete a bulk rule set"""
        def _delete():
            bulk_set = self.bulk_sets.find_one({"set_name": set_name})
            if not bulk_set:
                return {"success": False, "error": "Bulk set not found"}
            
            self.bulk_sets.delete_one({"set_name": set_name})
            return {
                "success": True,
                "deleted_set": {
                    "name": bulk_set.get("set_name"),
                    "target_id": bulk_set.get("target_id"),
                    "total_serials": bulk_set.get("total_serials"),
                    "total_rules": bulk_set.get("total_rules")
                }
            }
        
        try:
            return self._retry_operation(_delete, "Delete bulk set")
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def find_matching_bulk_rules(self, serial_name, quality):
        """
        Find all matching bulk rules for a serial+quality
        Returns list of targets to forward to
        """
        def _find():
            collection_with_read_pref = self.bulk_sets.with_options(
                read_preference=ReadPreference.SECONDARY_PREFERRED
            )
            
            bulk_sets = list(collection_with_read_pref.find({"status": "active"}))
            
            matches = []
            serial_lower = serial_name.lower()
            quality_lower = quality.lower()
            
            for bulk_set in bulk_sets:
                serials = bulk_set.get("serials", {})
                
                # Check if serial exists in this bulk set
                for serial_key, qualities in serials.items():
                    if serial_key.lower() == serial_lower:
                        # Check if quality matches
                        if quality_lower in [q.lower() for q in qualities]:
                            matches.append({
                                "target_id": bulk_set.get("target_id"),
                                "target_type": bulk_set.get("target_type"),
                                "topic_id": bulk_set.get("topic_id"),
                                "set_name": bulk_set.get("set_name")
                            })
                        break
            
            return matches
        
        result = self._retry_operation(_find, "Find matching bulk rules", allow_fallback=True)
        return result if result is not None else []
    
    # ==================== DUPLICATE MANAGEMENT ====================
    
    def is_duplicate(self, serial, episode, quality):
        """Check if video already forwarded with retry and fallback"""
        def _check():
            collection_with_read_pref = self.forwarded.with_options(
                read_preference=ReadPreference.SECONDARY_PREFERRED
            )
            exists = collection_with_read_pref.find_one({
                "serial": serial.lower(),
                "episode": episode.upper(),
                "quality": quality.lower()
            })
            return exists is not None
        
        result = self._retry_operation(_check, "Duplicate check", allow_fallback=True)
        
        if result is None:
            logger.warning(f"Duplicate check failed for {serial} {episode} {quality} - assuming not duplicate")
            return False
        
        return result
    
    def mark_forwarded(self, serial, episode, quality, target_ids):
        """
        Mark video as forwarded (UPDATED - supports multiple targets)
        
        Args:
            target_ids: List of target IDs or single ID
        """
        def _mark():
            # Ensure target_ids is a list
            if not isinstance(target_ids, list):
                target_ids_list = [target_ids]
            else:
                target_ids_list = target_ids
            
            doc = {
                "serial": serial.lower(),
                "episode": episode.upper(),
                "quality": quality.lower(),
                "forwarded_targets": target_ids_list,
                "forwarded_at": datetime.utcnow()
            }
            self.forwarded.insert_one(doc)
            return True
        
        try:
            return self._retry_operation(_mark, "Mark forwarded")
        except DuplicateKeyError:
            logger.warning(f"Already marked: {serial} {episode} {quality}")
            return False
        except Exception as e:
            logger.error(f"Mark forwarded failed: {e} - Video forwarded but not tracked in DB")
            return False
    
    def get_stats(self):
        """Get database statistics with retry and fallback"""
        def _stats():
            collection_rules = self.rules.with_options(
                read_preference=ReadPreference.SECONDARY_PREFERRED
            )
            collection_bulk = self.bulk_sets.with_options(
                read_preference=ReadPreference.SECONDARY_PREFERRED
            )
            collection_forwarded = self.forwarded.with_options(
                read_preference=ReadPreference.SECONDARY_PREFERRED
            )
            
            total_rules = collection_rules.count_documents({"status": "active"})
            total_bulk_sets = collection_bulk.count_documents({"status": "active"})
            
            # Calculate total bulk rules
            bulk_sets = list(collection_bulk.find({"status": "active"}))
            total_bulk_rules = sum(bs.get("total_rules", 0) for bs in bulk_sets)
            
            total_forwarded = collection_forwarded.count_documents({})
            
            return {
                "total_rules": total_rules,
                "total_bulk_sets": total_bulk_sets,
                "total_bulk_rules": total_bulk_rules,
                "total_forwarded": total_forwarded
            }
        
        result = self._retry_operation(_stats, "Get stats", allow_fallback=True)
        return result if result is not None else {
            "total_rules": 0,
            "total_bulk_sets": 0,
            "total_bulk_rules": 0,
            "total_forwarded": 0
        }
    
    # ==================== PENDING VIDEOS (for /teach command) ====================
    
    def save_pending_video(self, caption, file_id, from_chat_id, message_id):
        """Save video pending manual teaching"""
        def _save():
            # Remove old pending videos (older than 24 hours)
            cutoff = datetime.utcnow() - timedelta(hours=24)
            self.db['pending_videos'].delete_many({"timestamp": {"$lt": cutoff}})
            
            # Save new pending video
            doc = {
                "caption": caption,
                "file_id": file_id,
                "from_chat_id": from_chat_id,
                "message_id": message_id,
                "timestamp": datetime.utcnow(),
                "status": "pending"
            }
            result = self.db['pending_videos'].insert_one(doc)
            return str(result.inserted_id)
        
        return self._retry_operation(_save, "Save pending video", allow_fallback=True)
    
    def get_pending_video(self, video_id):
        """Get pending video by ID"""
        def _get():
            from bson.objectid import ObjectId
            collection_with_read_pref = self.db['pending_videos'].with_options(
                read_preference=ReadPreference.SECONDARY_PREFERRED
            )
            video = collection_with_read_pref.find_one({"_id": ObjectId(video_id)})
            return video
        
        return self._retry_operation(_get, "Get pending video", allow_fallback=True)
    
    def mark_pending_processed(self, video_id):
        """Mark pending video as processed"""
        def _mark():
            from bson.objectid import ObjectId
            self.db['pending_videos'].update_one(
                {"_id": ObjectId(video_id)},
                {"$set": {"status": "processed"}}
            )
            return True
        
        return self._retry_operation(_mark, "Mark pending processed", allow_fallback=True)
    
    def get_latest_pending_video(self, from_chat_id):
        """Get latest pending video from specific chat"""
        def _get():
            collection_with_read_pref = self.db['pending_videos'].with_options(
                read_preference=ReadPreference.SECONDARY_PREFERRED
            )
            video = collection_with_read_pref.find_one(
                {"from_chat_id": from_chat_id, "status": "pending"},
                sort=[("timestamp", -1)]
            )
            return video
        
        return self._retry_operation(_get, "Get latest pending", allow_fallback=True)