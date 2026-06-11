import logging
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest

logger = logging.getLogger(__name__)


class ListManager:
    """Manage paginated lists for rules and bulk sets"""
    
    def __init__(self):
        self.RULES_PER_PAGE = 10  # Rules per page
        self.BULK_SETS_PER_PAGE = 5  # Bulk sets per page
    
    def paginate_rules(self, rules, page=1):
        """
        Paginate normal rules list
        
        Args:
            rules: List of rule documents from DB
            page: Current page number
        
        Returns:
            (message, keyboard): Formatted message and pagination buttons
        """
        if not rules:
            return "📋 <b>Active Rules</b>\n\n❌ No active rules found", None
        
        total_rules = len(rules)
        total_pages = max(1, (total_rules + self.RULES_PER_PAGE - 1) // self.RULES_PER_PAGE)
        
        # Validate page
        page = max(1, min(page, total_pages))
        
        # Get rules for this page
        start_idx = (page - 1) * self.RULES_PER_PAGE
        end_idx = start_idx + self.RULES_PER_PAGE
        page_rules = rules[start_idx:end_idx]
        
        # Build message
        msg = (
            f"📋 <b>Active Rules</b>\n"
            f"Total: {total_rules} | Page {page}/{total_pages}\n\n"
            f"{'='*30}\n\n"
        )
        
        for idx, rule in enumerate(page_rules, start=start_idx + 1):
            serial = rule.get("serial_name", "Unknown")
            quality = rule.get("quality", "Unknown")
            target_id = rule.get("target_id", "Unknown")
            target_type = rule.get("target_type", "channel")
            topic_id = rule.get("topic_id")
            rule_id = str(rule.get("_id"))
            
            msg += f"<b>{idx}. {serial}</b> | {quality}\n"
            msg += f"   🎯 Target: <code>{target_id}</code> ({target_type})\n"
            
            if topic_id:
                msg += f"   💬 Topic: {topic_id}\n"
            
            msg += f"   🆔 ID: <code>{rule_id}</code>\n\n"
        
        msg += f"{'='*30}\n\n"
        msg += f"<i>Use /delete_rule &lt;rule_id&gt; to delete</i>"
        
        # Create keyboard
        keyboard = self._create_list_keyboard(page, total_pages, "rules")
        
        return msg, keyboard
    
    def paginate_bulk_sets(self, bulk_sets, page=1):
        """
        Paginate bulk sets list
        
        Args:
            bulk_sets: List of bulk set documents from DB
            page: Current page number
        
        Returns:
            (message, keyboard): Formatted message and pagination buttons
        """
        if not bulk_sets:
            return "📦 <b>Bulk Rule Sets</b>\n\n❌ No active bulk sets found", None
        
        total_sets = len(bulk_sets)
        total_pages = max(1, (total_sets + self.BULK_SETS_PER_PAGE - 1) // self.BULK_SETS_PER_PAGE)
        
        # Validate page
        page = max(1, min(page, total_pages))
        
        # Get sets for this page
        start_idx = (page - 1) * self.BULK_SETS_PER_PAGE
        end_idx = start_idx + self.BULK_SETS_PER_PAGE
        page_sets = bulk_sets[start_idx:end_idx]
        
        # Build message
        msg = (
            f"📦 <b>Bulk Rule Sets</b>\n"
            f"Total: {total_sets} | Page {page}/{total_pages}\n\n"
            f"{'='*30}\n\n"
        )
        
        for idx, bulk_set in enumerate(page_sets, start=start_idx + 1):
            set_name = bulk_set.get("set_name", "Unknown")
            target_id = bulk_set.get("target_id", "Unknown")
            target_type = bulk_set.get("target_type", "channel")
            topic_id = bulk_set.get("topic_id")
            total_serials = bulk_set.get("total_serials", 0)
            total_rules = bulk_set.get("total_rules", 0)
            created_at = bulk_set.get("created_at")
            
            date_str = created_at.strftime("%d %b %Y") if created_at else "Unknown"
            
            msg += f"<b>{idx}. {set_name}</b>\n"
            msg += f"   🎯 Target: <code>{target_id}</code> ({target_type})\n"
            
            if topic_id:
                msg += f"   💬 Topic: {topic_id}\n"
            
            msg += f"   📊 {total_serials} serials | {total_rules} rules\n"
            msg += f"   📅 Created: {date_str}\n"
            msg += f"   🔗 /bulk_view {set_name}\n"
            msg += f"   🗑️ /bulk_delete {set_name}\n\n"
        
        msg += f"{'='*30}\n\n"
        msg += f"<i>Use commands above to manage sets</i>"
        
        # Create keyboard
        keyboard = self._create_list_keyboard(page, total_pages, "bulk")
        
        return msg, keyboard
    
    def _create_list_keyboard(self, current_page, total_pages, list_type):
        """
        Create pagination keyboard for lists
        
        Args:
            current_page: Current page number
            total_pages: Total number of pages
            list_type: "rules" or "bulk"
        
        Returns:
            InlineKeyboardMarkup or None
        """
        if total_pages <= 1:
            return None
        
        buttons = []
        
        # Previous button
        if current_page > 1:
            buttons.append(
                InlineKeyboardButton(
                    "◀️ Previous",
                    callback_data=f"list:{list_type}:{current_page-1}"
                )
            )
        
        # Page indicator
        buttons.append(
            InlineKeyboardButton(
                f"📄 {current_page}/{total_pages}",
                callback_data="list:noop"
            )
        )
        
        # Next button
        if current_page < total_pages:
            buttons.append(
                InlineKeyboardButton(
                    "Next ▶️",
                    callback_data=f"list:{list_type}:{current_page+1}"
                )
            )
        
        return InlineKeyboardMarkup([buttons])
    
    async def handle_list_callback(self, update, context, db):
        """
        Handle pagination button clicks for lists
        
        Args:
            update: Telegram update
            context: Callback context
            db: Database instance
        """
        query = update.callback_query
        await query.answer()
        
        try:
            callback_data = query.data
            
            if callback_data == "list:noop":
                return
            
            # Parse: "list:rules:2" or "list:bulk:3"
            parts = callback_data.split(":")
            if len(parts) != 3:
                return
            
            list_type = parts[1]
            page = int(parts[2])
            
            if list_type == "rules":
                # Get rules from DB
                rules = db.get_all_rules()
                msg, keyboard = self.paginate_rules(rules, page)
            elif list_type == "bulk":
                # Get bulk sets from DB
                bulk_sets = db.get_all_bulk_sets()
                msg, keyboard = self.paginate_bulk_sets(bulk_sets, page)
            else:
                return
            
            # Edit message
            await query.edit_message_text(
                text=msg,
                reply_markup=keyboard,
                parse_mode='HTML'
            )
            
            logger.debug(f"List page changed: {list_type} page {page}")
            
        except BadRequest as e:
            logger.warning(f"List pagination error: {e}")
            await query.answer("❌ Error changing page", show_alert=True)
        except Exception as e:
            logger.error(f"List callback error: {e}")
            await query.answer("❌ Error", show_alert=True)