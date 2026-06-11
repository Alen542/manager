import asyncio
import logging
from datetime import datetime, timedelta
import pytz
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest
from database import Database
from config import NOTIFICATION_CHANNEL_ID, BOT_TOKEN

logger = logging.getLogger(__name__)


class DailyStatsManager:
    def __init__(self, db: Database, bot: Bot, notification_channel: int):
        """
        Initialize Daily Stats Manager
        
        Args:
            db: Database instance
            bot: Telegram Bot instance
            notification_channel: Channel ID for posting stats
        """
        self.db = db
        self.bot = bot
        self.notification_channel = notification_channel
        self.stats_collection = db.db['daily_stats']
        self.is_running = False
        
        # IST timezone
        self.IST = pytz.timezone('Asia/Kolkata')
        
        # Pagination settings
        self.ITEMS_PER_PAGE = 15
        
        # Create index
        try:
            self.stats_collection.create_index([("date", 1)], unique=True)
        except:
            pass
    
    async def start(self):
        """Start the daily stats scheduler"""
        self.is_running = True
        logger.info("✅ Daily stats scheduler started")
        
        # Check if today's post exists on startup
        await self._check_and_create_today_post()
        
        while self.is_running:
            try:
                # Get next 2 AM IST
                next_2am = self._get_next_2am_ist()
                now_ist = datetime.now(self.IST)
                
                sleep_seconds = (next_2am - now_ist).total_seconds()
                
                if sleep_seconds > 0:
                    logger.info(f"⏰ Next stats post at: {next_2am.strftime('%Y-%m-%d %I:%M %p IST')}")
                    await asyncio.sleep(sleep_seconds)
                
                # Post new day's stats
                await self.post_daily_stats()
                
                # Sleep 2 minutes to avoid duplicate
                await asyncio.sleep(120)
                
            except Exception as e:
                logger.error(f"Scheduler error: {e}")
                await asyncio.sleep(300)
    
    def _get_next_2am_ist(self):
        """
        Get next 2 AM IST datetime
        Returns timezone-aware datetime object
        """
        now_ist = datetime.now(self.IST)
        
        # Today's 2 AM
        today_2am = now_ist.replace(hour=2, minute=0, second=0, microsecond=0)
        
        # If it's already past 2 AM, get tomorrow's 2 AM
        if now_ist >= today_2am:
            next_2am = today_2am + timedelta(days=1)
        else:
            next_2am = today_2am
        
        return next_2am
    
    def _get_current_stats_date(self):
        """
        Get current stats date based on 2 AM cutoff
        
        If current time is before 2 AM: return yesterday's date
        If current time is after 2 AM: return today's date
        
        Example:
        - 2024-03-20 01:30 AM → returns "2024-03-19"
        - 2024-03-20 02:30 AM → returns "2024-03-20"
        """
        now_ist = datetime.now(self.IST)
        
        # If before 2 AM, use yesterday's date
        if now_ist.hour < 2:
            stats_date = (now_ist - timedelta(days=1)).strftime('%Y-%m-%d')
        else:
            stats_date = now_ist.strftime('%Y-%m-%d')
        
        return stats_date
    
    def _get_stats_date_range(self, date_str):
        """
        Get start and end time for a stats date
        
        Args:
            date_str: "2024-03-20"
        
        Returns:
            (start_time, end_time) - both timezone-aware IST datetimes
            
        Example for "2024-03-20":
            start: 2024-03-20 02:00:00 IST
            end:   2024-03-21 01:59:59 IST
        """
        # Parse date
        date_obj = datetime.strptime(date_str, '%Y-%m-%d')
        
        # Start: 2 AM on this date (IST)
        start_time = self.IST.localize(
            datetime(date_obj.year, date_obj.month, date_obj.day, 2, 0, 0)
        )
        
        # End: 1:59:59 AM next day (IST)
        end_time = self.IST.localize(
            datetime(date_obj.year, date_obj.month, date_obj.day, 1, 59, 59)
        ) + timedelta(days=1)
        
        return start_time, end_time
    
    async def _check_and_create_today_post(self):
        """Check and create today's post if missing"""
        try:
            current_date = self._get_current_stats_date()
            existing_post = self.stats_collection.find_one({'date': current_date})
            
            if existing_post:
                logger.info(f"✅ Stats exist for {current_date} (Msg: {existing_post['message_id']})")
                return
            
            logger.info(f"📊 Creating stats post for {current_date}...")
            await self.post_daily_stats()
            
        except Exception as e:
            logger.error(f"Check/create error: {e}")
    
    async def post_daily_stats(self):
        """Post daily statistics with pagination"""
        try:
            current_date = self._get_current_stats_date()
            
            # Check if already posted
            existing_post = self.stats_collection.find_one({'date': current_date})
            if existing_post:
                logger.info(f"Stats already posted for {current_date}")
                return
            
            logger.info(f"📊 Generating stats for {current_date}...")
            
            # Get grouped rules
            grouped_rules = await self._get_grouped_rules(current_date)
            
            # Generate first page
            msg, keyboard = self._generate_page(grouped_rules, page=1, date=current_date)
            
            # Post to channel
            sent_message = await self.bot.send_message(
                chat_id=self.notification_channel,
                text=msg,
                reply_markup=keyboard,
                parse_mode='HTML',
                disable_notification=True
            )
            
            # Pin the message
            try:
                await self.bot.pin_chat_message(
                    chat_id=self.notification_channel,
                    message_id=sent_message.message_id,
                    disable_notification=True
                )
                logger.info("📌 Stats message pinned")
            except Exception as e:
                logger.warning(f"Pin failed: {e}")
            
            # Save message info
            self._save_daily_stats_message(current_date, sent_message.message_id)
            
            logger.info(f"✅ Stats posted for {current_date}: Msg {sent_message.message_id}")
            
        except Exception as e:
            logger.error(f"Post failed: {e}")
    
    async def _get_grouped_rules(self, date):
        """
        Group rules by serial+quality with all targets
        """
        grouped = {}
        
        # Process normal rules
        normal_rules = self.db.get_all_rules()
        for rule in normal_rules:
            serial = rule.get('serial_name', 'Unknown')
            quality = rule.get('quality', 'Unknown')
            target_id = rule.get('target_id')
            target_type = rule.get('target_type', 'channel')
            topic_id = rule.get('topic_id')
            
            key = f"{serial}|{quality}"
            
            if key not in grouped:
                grouped[key] = {
                    "serial": serial,
                    "quality": quality,
                    "targets": [],
                    "forwarded": self._check_forwarded_in_date_range(serial, quality, date)
                }
            
            # Get target name
            target_name = await self._get_target_name(target_id, topic_id)
            
            grouped[key]["targets"].append({
                "id": target_id,
                "name": target_name,
                "type": target_type,
                "topic_id": topic_id
            })
        
        # Process bulk sets
        bulk_sets = self.db.get_all_bulk_sets()
        for bulk_set in bulk_sets:
            target_id = bulk_set.get('target_id')
            target_type = bulk_set.get('target_type', 'channel')
            topic_id = bulk_set.get('topic_id')
            serials = bulk_set.get('serials', {})
            
            target_name = await self._get_target_name(target_id, topic_id)
            
            for serial_name, qualities in serials.items():
                for quality in qualities:
                    key = f"{serial_name}|{quality}"
                    
                    if key not in grouped:
                        grouped[key] = {
                            "serial": serial_name,
                            "quality": quality,
                            "targets": [],
                            "forwarded": self._check_forwarded_in_date_range(serial_name, quality, date)
                        }
                    
                    grouped[key]["targets"].append({
                        "id": target_id,
                        "name": target_name,
                        "type": target_type,
                        "topic_id": topic_id
                    })
        
        return grouped
    
    def _generate_page(self, grouped_rules, page, date):
        """Generate a specific page of stats"""
        rules_list = list(grouped_rules.items())
        total_rules = len(rules_list)
        total_pages = max(1, (total_rules + self.ITEMS_PER_PAGE - 1) // self.ITEMS_PER_PAGE)
        
        page = max(1, min(page, total_pages))
        
        start_idx = (page - 1) * self.ITEMS_PER_PAGE
        end_idx = start_idx + self.ITEMS_PER_PAGE
        page_rules = rules_list[start_idx:end_idx]
        
        # Header
        date_obj = datetime.strptime(date, '%Y-%m-%d')
        readable_date = date_obj.strftime('%d %B %Y')
        
        now_ist = datetime.now(self.IST)
        
        msg = (
            f"📊 <b>Daily Forwarding Statistics</b>\n"
            f"📅 {readable_date}\n"
            f"⏰ Updated: {now_ist.strftime('%I:%M %p IST')}\n"
            f"📄 Page {page}/{total_pages}\n\n"
            f"{'='*30}\n\n"
        )
        
        # Rules
        for idx, (key, rule_data) in enumerate(page_rules, start=start_idx + 1):
            serial = rule_data["serial"]
            quality = rule_data["quality"]
            targets = rule_data["targets"]
            forwarded = rule_data["forwarded"]
            
            status = "✅" if forwarded else "❌"
            
            msg += f"{status} <b>{serial}</b> | {quality}\n"
            
            for target in targets:
                target_name = target["name"]
                target_id = target["id"]
                topic_id = target["topic_id"]
                
                msg += f"   📍 {target_name} | <code>{target_id}</code>"
                
                if topic_id:
                    msg += f" | 💬 {topic_id}"
                
                msg += "\n"
            
            msg += "\n"
        
        # Summary on last page
        if page == total_pages:
            total_forwarded = sum(1 for _, r in rules_list if r["forwarded"])
            total_not_forwarded = total_rules - total_forwarded
            
            msg += f"{'='*30}\n\n"
            msg += "<b>📈 Summary</b>\n"
            msg += f"📊 Total Rules: {total_rules}\n"
            msg += f"✅ Forwarded: {total_forwarded}\n"
            msg += f"❌ Not Forwarded: {total_not_forwarded}\n"
            
            if total_rules > 0:
                percentage = (total_forwarded / total_rules) * 100
                msg += f"📉 Success: {percentage:.1f}%\n"
        
        msg += f"\n<i>Updated: {now_ist.strftime('%I:%M:%S %p IST')}</i>"
        
        keyboard = self._create_pagination_keyboard(page, total_pages, date)
        
        return msg, keyboard
    
    def _create_pagination_keyboard(self, current_page, total_pages, date):
        """Create pagination buttons"""
        if total_pages <= 1:
            return None
        
        buttons = []
        
        if current_page > 1:
            buttons.append(
                InlineKeyboardButton(
                    "◀️ Previous",
                    callback_data=f"stats_page:{date}:{current_page-1}"
                )
            )
        
        buttons.append(
            InlineKeyboardButton(
                f"📄 {current_page}/{total_pages}",
                callback_data="stats_page:noop"
            )
        )
        
        if current_page < total_pages:
            buttons.append(
                InlineKeyboardButton(
                    "Next ▶️",
                    callback_data=f"stats_page:{date}:{current_page+1}"
                )
            )
        
        return InlineKeyboardMarkup([buttons])
    
    async def handle_pagination_callback(self, update, context):
        """Handle button clicks"""
        query = update.callback_query
        await query.answer()
        
        try:
            callback_data = query.data
            
            if callback_data == "stats_page:noop":
                return
            
            parts = callback_data.split(":")
            if len(parts) != 3:
                return
            
            date = parts[1]
            page = int(parts[2])
            
            grouped_rules = await self._get_grouped_rules(date)
            msg, keyboard = self._generate_page(grouped_rules, page, date)
            
            await query.edit_message_text(
                text=msg,
                reply_markup=keyboard,
                parse_mode='HTML'
            )
            
            logger.debug(f"Page changed to {page}")
            
        except Exception as e:
            logger.error(f"Pagination error: {e}")
            await query.answer("❌ Error", show_alert=True)
    
    async def _get_target_name(self, target_id, topic_id=None):
        """Get target name"""
        try:
            chat = await self.bot.get_chat(target_id)
            name = chat.title or chat.username or "Unknown"
            
            if len(name) > 25:
                name = name[:22] + "..."
            
            return name
        except Exception as e:
            return "Unknown"
    
    def _check_forwarded_in_date_range(self, serial, quality, date_str):
        """
        Check if forwarded within the date's range (2 AM to next 2 AM)
        
        Args:
            serial: Serial name
            quality: Quality
            date_str: "2024-03-20"
        
        Returns:
            bool: True if forwarded in this period
        """
        try:
            # Get date range
            start_time, end_time = self._get_stats_date_range(date_str)
            
            # Convert to UTC for MongoDB query (MongoDB stores in UTC)
            start_utc = start_time.astimezone(pytz.UTC)
            end_utc = end_time.astimezone(pytz.UTC)
            
            # Query
            result = self.db.forwarded.find_one({
                'serial': serial.lower(),
                'quality': quality.lower(),
                'forwarded_at': {
                    '$gte': start_utc.replace(tzinfo=None),  # MongoDB doesn't store timezone
                    '$lte': end_utc.replace(tzinfo=None)
                }
            })
            
            return result is not None
            
        except Exception as e:
            logger.debug(f"Check forwarded error: {e}")
            return False
    
    def _save_daily_stats_message(self, date, message_id):
        """Save message ID"""
        try:
            self.stats_collection.update_one(
                {'date': date},
                {
                    '$set': {
                        'message_id': message_id,
                        'created_at': datetime.now(self.IST)
                    }
                },
                upsert=True
            )
        except Exception as e:
            logger.error(f"Save failed: {e}")
    
    async def update_stats_on_forward(self, serial, quality):
        """Update stats after forward"""
        try:
            current_date = self._get_current_stats_date()
            stats_record = self.stats_collection.find_one({'date': current_date})
            
            if not stats_record:
                logger.info("📊 Creating stats (forward trigger)")
                await self.post_daily_stats()
                return
            
            message_id = stats_record['message_id']
            
            # Get current page
            try:
                current_msg = await self.bot.get_message(
                    chat_id=self.notification_channel,
                    message_id=message_id
                )
                
                import re
                page_match = re.search(r'📄 Page (\d+)/(\d+)', current_msg.text)
                current_page = int(page_match.group(1)) if page_match else 1
            except:
                current_page = 1
            
            grouped_rules = await self._get_grouped_rules(current_date)
            msg, keyboard = self._generate_page(grouped_rules, current_page, current_date)
            
            await self.bot.edit_message_text(
                chat_id=self.notification_channel,
                message_id=message_id,
                text=msg,
                reply_markup=keyboard,
                parse_mode='HTML'
            )
            
            logger.debug(f"✅ Stats updated: {serial} | {quality}")
            
        except BadRequest as e:
            if "message is not modified" not in str(e).lower():
                logger.warning(f"Update failed: {e}")
        except Exception as e:
            logger.warning(f"Update error: {e}")
    
    async def manual_refresh_stats(self):
        """Manual refresh"""
        try:
            current_date = self._get_current_stats_date()
            stats_record = self.stats_collection.find_one({'date': current_date})
            
            if not stats_record:
                await self.post_daily_stats()
                return {"success": True, "message": "Stats created"}
            
            message_id = stats_record['message_id']
            grouped_rules = await self._get_grouped_rules(current_date)
            msg, keyboard = self._generate_page(grouped_rules, 1, current_date)
            
            await self.bot.edit_message_text(
                chat_id=self.notification_channel,
                message_id=message_id,
                text=msg,
                reply_markup=keyboard,
                parse_mode='HTML'
            )
            
            return {"success": True, "message": "Refreshed"}
            
        except Exception as e:
            return {"success": False, "message": str(e)}
    
    def stop(self):
        """Stop scheduler"""
        self.is_running = False
        logger.info("🛑 Scheduler stopped")