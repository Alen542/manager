import logging
import asyncio
from datetime import datetime
from io import BytesIO
from telegram import Update, BotCommand
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ChatMemberHandler,
    filters,
    ContextTypes,
    ConversationHandler
)
from telegram.constants import ChatMemberStatus

from config import (
    BOT_TOKEN,
    MONITORING_GROUP_ID,
    DEFAULT_TARGET_ID,
    DEFAULT_TARGET_TYPE,
    DEFAULT_TOPIC_ID,
    NOTIFICATION_CHANNEL_ID,  # NEW
    AUTHORIZED_USERS,
    LOG_LEVEL,
    BOT_COMMANDS,
    CHANNEL_ID_DISPLAY_DURATION,
    HEALTH_CHECK_INTERVAL,
    VALID_TARGET_TYPES
)
from database import Database
from utils import (
    extract_serial_quality,
    rename_caption,
    is_authorized,
    parse_bulk_file,
    generate_bulk_file_content
)
from daily_stats import DailyStatsManager
from list_manager import ListManager  # NEW

# ==================== LOGGING CONFIGURATION ====================
logging.basicConfig(
    format='[%(asctime)s] %(levelname)s: %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S',
    level=getattr(logging, LOG_LEVEL)
)

logger = logging.getLogger(__name__)

# Suppress verbose library logs
logging.getLogger("telegram").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("pymongo").setLevel(logging.WARNING)

# ==================== GLOBAL STATE ====================
db = None
daily_stats = None
list_manager = ListManager()  # NEW
session_stats = {
    "videos_forwarded": 0,
    "videos_skipped": 0,
    "unmatched_videos": 0,
    "taught_videos": 0,
    "default_forwards": 0  # NEW
}

# Conversation states for bulk_delete confirmation
CONFIRM_DELETE = 1


# ==================== COMMAND HANDLERS ====================

async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /start command"""
    user_id = update.effective_user.id
    
    if not is_authorized(user_id, AUTHORIZED_USERS):
        await update.message.reply_text(
            f"❌ Unauthorized\n\nYour ID: `{user_id}`",
            parse_mode='Markdown'
        )
        return
    
    msg = (
        "🚀 <b>Serial Video Organizer Bot</b>\n\n"
        "✅ Bot is active and running\n\n"
        "<b>Available Commands:</b>\n"
        "/add_rule - Add new forwarding rule\n"
        "/list_rules - View all rules\n"
        "/delete_rule - Delete a rule\n"
        "/bulk_add - Add bulk rules via file\n"
        "/bulk_list - List bulk rule sets\n"
        "/bulk_view - View/download bulk set\n"
        "/bulk_delete - Delete bulk set\n"
        "/teach - Teach bot about undetected video\n"
        "/stats - View statistics\n"
        "/help - Show help\n\n"
        "Bot monitors videos and forwards based on rules"
    )
    
    await update.message.reply_text(msg, parse_mode='HTML')


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /help command (UPDATED with topic link examples)"""
    user_id = update.effective_user.id
    
    if not is_authorized(user_id, AUTHORIZED_USERS):
        return
    
    msg = (
        "📚 <b>Bot Help Guide</b>\n\n"
        "<b>Command Usage:</b>\n\n"
        "1️⃣ <b>Add Rule - Basic</b>\n"
        "   <code>/add_rule &lt;serial&gt; &lt;quality&gt; &lt;channel_id&gt;</code>\n"
        "   Example: <code>/add_rule Kusum 1080p -1001234567890</code>\n\n"
        
        "2️⃣ <b>Add Rule - With Target Type</b>\n"
        "   <code>/add_rule &lt;serial&gt; &lt;quality&gt; &lt;id&gt; &lt;type&gt;</code>\n"
        "   Example: <code>/add_rule Kusum 720p -1002345678901 group</code>\n"
        "   Types: channel, group, supergroup\n\n"
        
        "3️⃣ <b>Add Rule - Topic (Method 1: Link)</b>\n"
        "   <code>/add_rule &lt;serial&gt; &lt;quality&gt; &lt;topic_link&gt;</code>\n"
        "   Example: <code>/add_rule Kusum 1080p https://t.me/c/3407178305/2987</code>\n"
        "   ✅ Recommended - Easiest method!\n\n"
        
        "4️⃣ <b>Add Rule - Topic (Method 2: IDs)</b>\n"
        "   <code>/add_rule &lt;serial&gt; &lt;quality&gt; &lt;channel_id&gt; topic &lt;topic_id&gt;</code>\n"
        "   Example: <code>/add_rule Kusum 1080p -1003407178305 topic 2987</code>\n\n"
        
        "5️⃣ <code>/list_rules</code>\n"
        "   Shows all active forwarding rules\n\n"
        
        "6️⃣ <code>/delete_rule &lt;rule_id&gt;</code>\n"
        "   Example: <code>/delete_rule 507f1f77bcf86cd799439011</code>\n\n"
        
        "7️⃣ <code>/bulk_add</code>\n"
        "   Upload a .txt file with bulk rules\n\n"
        
        "8️⃣ <code>/bulk_list</code>\n"
        "   Shows all bulk rule sets\n\n"
        
        "9️⃣ <code>/bulk_view &lt;set_name&gt;</code>\n"
        "   Download bulk set as file\n\n"
        
        "🔟 <code>/bulk_delete &lt;set_name&gt;</code>\n"
        "   Delete entire bulk set\n\n"
        
        "1️⃣1️⃣ <code>/teach &lt;serial&gt; | &lt;episode&gt; | &lt;quality&gt;</code>\n"
        "   Example: <code>/teach Kusum | S01E193 | 1080p</code>\n\n"
        
        "1️⃣2️⃣ <code>/stats</code>\n"
        "   View bot statistics\n\n"
        
        "<b>💡 How to get Topic Link:</b>\n"
        "1. Open topic in Telegram\n"
        "2. Click topic name → Copy Link\n"
        "3. Use that link in /add_rule command\n\n"
        
        "<b>Features:</b>\n"
        "✅ Universal default forwarding\n"
        "✅ Rule-based multi-destination\n"
        "✅ Topic support (forums)\n"
        "✅ Bulk rule management\n"
        "✅ Automatic duplicate prevention\n"
        "✅ Smart serial/quality detection"
    )
    
    await update.message.reply_text(msg, parse_mode='HTML')


async def add_rule_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /add_rule command (FIXED - Topic link only)"""
    user_id = update.effective_user.id
    
    if not is_authorized(user_id, AUTHORIZED_USERS):
        await update.message.reply_text("❌ Unauthorized")
        return
    
    # Check minimum arguments
    if len(context.args) < 3:
        await update.message.reply_text(
            "❌ <b>Invalid Format</b>\n\n"
            "<b>Usage:</b>\n"
            "<code>/add_rule &lt;serial&gt; &lt;quality&gt; &lt;target&gt; [type]</code>\n\n"
            "<b>Examples:</b>\n\n"
            "1️⃣ <b>Channel/Group:</b>\n"
            "   <code>/add_rule Kusum 1080p -1001234567890</code>\n"
            "   <code>/add_rule Kusum 1080p -1001234567890 group</code>\n\n"
            "2️⃣ <b>Topic (use link ONLY):</b>\n"
            "   <code>/add_rule Kusum 1080p https://t.me/c/3407178305/2987</code>\n\n"
            "💡 <b>How to get topic link:</b>\n"
            "   • Open topic in Telegram\n"
            "   • Tap topic name → Copy Link\n"
            "   • Paste in command",
            parse_mode='HTML'
        )
        return
    
    try:
        args_list = context.args.copy()
        
        target_id = None
        target_type = "channel"  # default
        topic_id = None
        
        # Check last argument
        last_arg = args_list[-1]
        
        # ==================== TOPIC LINK DETECTION ====================
        if "t.me/c/" in last_arg:
            # Parse topic link: https://t.me/c/3407178305/2987
            try:
                # Extract the numeric parts
                link_clean = last_arg.split("t.me/c/")[1]
                link_parts = link_clean.split("/")
                
                if len(link_parts) == 2:
                    channel_numeric_id = link_parts[0]
                    topic_id = int(link_parts[1])
                    # Convert numeric ID to full ID: -100 + numeric_id
                    target_id = int(f"-100{channel_numeric_id}")
                    target_type = "topic"
                    args_list.pop()  # Remove link
                else:
                    raise ValueError("Invalid topic link format")
            except Exception as e:
                await update.message.reply_text(
                    f"❌ <b>Invalid Topic Link</b>\n\n"
                    f"Expected format:\n"
                    f"<code>https://t.me/c/XXXXXXXXXX/YYYY</code>\n\n"
                    f"Example:\n"
                    f"<code>https://t.me/c/3407178305/2987</code>\n\n"
                    f"💡 Copy link from topic in Telegram",
                    parse_mode='HTML'
                )
                return
        
        # ==================== CHANNEL/GROUP ID DETECTION ====================
        else:
            # Check if last arg is target_type keyword
            if last_arg.lower() in ["channel", "group", "supergroup"]:
                target_type = last_arg.lower()
                args_list.pop()
                
                # Get target_id (should be before target_type)
                if len(args_list) >= 1:
                    target_id_arg = args_list[-1]
                    if target_id_arg.lstrip('-').isdigit():
                        target_id = int(target_id_arg)
                        args_list.pop()
                    else:
                        await update.message.reply_text(
                            f"❌ Invalid target ID\n\n"
                            f"Format: <code>/add_rule Serial Quality -1001234567890 {target_type}</code>",
                            parse_mode='HTML'
                        )
                        return
            
            # Last arg is target_id (default to channel)
            elif last_arg.lstrip('-').isdigit():
                target_id = int(last_arg)
                args_list.pop()
                # target_type already set to "channel"
            
            else:
                await update.message.reply_text(
                    "❌ <b>Invalid Target</b>\n\n"
                    "Target must be:\n"
                    "• Channel/Group ID: <code>-1001234567890</code>\n"
                    "• Topic Link: <code>https://t.me/c/3407178305/2987</code>",
                    parse_mode='HTML'
                )
                return
        
        # ==================== PARSE SERIAL AND QUALITY ====================
        if len(args_list) < 2:
            await update.message.reply_text(
                "❌ Missing serial name or quality",
                parse_mode='HTML'
            )
            return
        
        # Last remaining arg is quality
        quality = args_list[-1]
        args_list.pop()
        
        # Remaining args are serial name
        serial_name = ' '.join(args_list)
        
        # ==================== VALIDATION ====================
        if not serial_name:
            await update.message.reply_text("❌ Serial name is required", parse_mode='HTML')
            return
        
        if not target_id:
            await update.message.reply_text("❌ Target ID is required", parse_mode='HTML')
            return
        
        # ==================== ADD TO DATABASE ====================
        result = db.add_rule(serial_name, quality, target_id, target_type, topic_id, user_id)
        
        if result["success"]:
            msg = (
                f"✅ <b>Rule Added Successfully</b>\n\n"
                f"📺 Serial: <b>{serial_name}</b>\n"
                f"🎨 Quality: <b>{quality}</b>\n"
                f"🎯 Target ID: <code>{target_id}</code>\n"
                f"📁 Type: <b>{target_type}</b>\n"
            )
            if topic_id:
                msg += f"💬 Topic ID: <code>{topic_id}</code>\n"
                msg += f"🔗 Link: <code>https://t.me/c/{str(target_id)[4:]}/{topic_id}</code>\n"
            msg += f"\n🆔 Rule ID: <code>{result['rule_id']}</code>"
        else:
            msg = f"❌ <b>Failed to Add Rule</b>\n\n{result['error']}"
        
        await update.message.reply_text(msg, parse_mode='HTML')
        
    except Exception as e:
        logger.error(f"Add rule error: {e}", exc_info=True)
        await update.message.reply_text(
            f"❌ <b>Error</b>\n\n{str(e)}",
            parse_mode='HTML'
        )


async def list_rules_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /list_rules command (UPDATED - with pagination)"""
    user_id = update.effective_user.id
    
    if not is_authorized(user_id, AUTHORIZED_USERS):
        await update.message.reply_text("❌ Unauthorized")
        return
    
    # Get all rules
    rules = db.get_all_rules()
    
    # Paginate
    msg, keyboard = list_manager.paginate_rules(rules, page=1)
    
    # Send message
    await update.message.reply_text(
        text=msg,
        reply_markup=keyboard,
        parse_mode='HTML'
    )


async def delete_rule_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /delete_rule command"""
    user_id = update.effective_user.id
    
    if not is_authorized(user_id, AUTHORIZED_USERS):
        await update.message.reply_text("❌ Unauthorized")
        return
    
    if len(context.args) != 1:
        await update.message.reply_text(
            "❌ <b>Invalid Format</b>\n\n"
            "<b>Usage:</b>\n"
            "<code>/delete_rule &lt;rule_id&gt;</code>\n\n"
            "Get rule ID from /list_rules",
            parse_mode='HTML'
        )
        return
    
    rule_id = context.args[0]
    result = db.delete_rule(rule_id)
    
    if result["success"]:
        deleted = result["deleted_rule"]
        msg = (
            f"✅ <b>Rule Deleted Successfully</b>\n\n"
            f"📺 Serial: {deleted['serial']}\n"
            f"🎨 Quality: {deleted['quality']}\n"
            f"🎯 Target: {deleted['target_id']} ({deleted['target_type']})\n"
            f"🆔 Rule ID: <code>{rule_id}</code>"
        )
    else:
        msg = f"❌ <b>Failed to Delete Rule</b>\n\n{result['error']}"
    
    await update.message.reply_text(msg, parse_mode='HTML')


# ==================== BULK COMMAND HANDLERS (NEW) ====================

async def bulk_add_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /bulk_add command - wait for file upload"""
    user_id = update.effective_user.id
    
    if not is_authorized(user_id, AUTHORIZED_USERS):
        await update.message.reply_text("❌ Unauthorized")
        return
    
    msg = (
        "📤 <b>Upload Bulk Rule File</b>\n\n"
        "Please upload a <code>.txt</code> file with the following format:\n\n"
        "<code>SET_NAME: Channel_Hindi_Serials\n"
        "TARGET_ID: -1001234567890\n"
        "TARGET_TYPE: channel\n\n"
        "Kusum: 720p, 1080p\n"
        "Mithai: 480p, 720p\n"
        "Gouri: 1080p</code>\n\n"
        "⚠️ File must be plain text (.txt)"
    )
    
    await update.message.reply_text(msg, parse_mode='HTML')


async def bulk_list_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /bulk_list command (UPDATED - with pagination)"""
    user_id = update.effective_user.id
    
    if not is_authorized(user_id, AUTHORIZED_USERS):
        await update.message.reply_text("❌ Unauthorized")
        return
    
    # Get all bulk sets
    bulk_sets = db.get_all_bulk_sets()
    
    # Paginate
    msg, keyboard = list_manager.paginate_bulk_sets(bulk_sets, page=1)
    
    # Send message
    await update.message.reply_text(
        text=msg,
        reply_markup=keyboard,
        parse_mode='HTML'
    )


async def bulk_view_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /bulk_view command - download bulk set as file"""
    user_id = update.effective_user.id
    
    if not is_authorized(user_id, AUTHORIZED_USERS):
        await update.message.reply_text("❌ Unauthorized")
        return
    
    if len(context.args) < 1:
        await update.message.reply_text(
            "❌ <b>Invalid Format</b>\n\n"
            "<b>Usage:</b>\n"
            "<code>/bulk_view &lt;set_name&gt;</code>\n\n"
            "Get set name from /bulk_list",
            parse_mode='HTML'
        )
        return
    
    set_name = ' '.join(context.args)
    
    # Get bulk set
    bulk_set = db.get_bulk_set_by_name(set_name)
    
    if not bulk_set:
        await update.message.reply_text(
            f"❌ Bulk set '<b>{set_name}</b>' not found\n\n"
            "Use /bulk_list to see available sets",
            parse_mode='HTML'
        )
        return
    
    # Generate file content
    file_content = generate_bulk_file_content(bulk_set)
    
    # Create file
    file_bytes = BytesIO(file_content.encode('utf-8'))
    file_bytes.name = f"{set_name}.txt"
    
    # Caption
    caption = (
        f"📥 <b>Bulk Rule Set Export</b>\n\n"
        f"📦 Set: {set_name}\n"
        f"🎯 Target: {bulk_set.get('target_id')} ({bulk_set.get('target_type')})\n"
        f"📊 {bulk_set.get('total_serials')} serials, {bulk_set.get('total_rules')} rules\n\n"
        f"Edit this file and re-upload with /bulk_add to update"
    )
    
    await update.message.reply_document(
        document=file_bytes,
        filename=f"{set_name}.txt",
        caption=caption,
        parse_mode='HTML'
    )


async def bulk_delete_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /bulk_delete command - delete bulk set with confirmation"""
    user_id = update.effective_user.id
    
    if not is_authorized(user_id, AUTHORIZED_USERS):
        await update.message.reply_text("❌ Unauthorized")
        return
    
    if len(context.args) < 1:
        await update.message.reply_text(
            "❌ <b>Invalid Format</b>\n\n"
            "<b>Usage:</b>\n"
            "<code>/bulk_delete &lt;set_name&gt;</code>\n\n"
            "Get set name from /bulk_list",
            parse_mode='HTML'
        )
        return
    
    set_name = ' '.join(context.args)
    
    # Get bulk set
    bulk_set = db.get_bulk_set_by_name(set_name)
    
    if not bulk_set:
        await update.message.reply_text(
            f"❌ Bulk set '<b>{set_name}</b>' not found",
            parse_mode='HTML'
        )
        return
    
    # Store set_name in context for confirmation
    context.user_data['delete_set_name'] = set_name
    
    # Ask for confirmation
    msg = (
        f"⚠️ <b>Delete Bulk Rule Set?</b>\n\n"
        f"📦 Set: <b>{set_name}</b>\n"
        f"🎯 Target: {bulk_set.get('target_id')}\n"
        f"📊 {bulk_set.get('total_serials')} serials, {bulk_set.get('total_rules')} rules\n\n"
        f"⚠️ This will DELETE all rules in this set.\n\n"
        f"Type <code>CONFIRM</code> to proceed or /cancel to abort"
    )
    
    await update.message.reply_text(msg, parse_mode='HTML')
    
    return CONFIRM_DELETE


async def confirm_bulk_delete(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle confirmation for bulk delete"""
    user_text = update.message.text.strip().upper()
    
    if user_text != "CONFIRM":
        await update.message.reply_text(
            "❌ Invalid confirmation. Type exactly: <code>CONFIRM</code>",
            parse_mode='HTML'
        )
        return CONFIRM_DELETE
    
    set_name = context.user_data.get('delete_set_name')
    
    if not set_name:
        await update.message.reply_text("❌ Session expired. Please try again.")
        return ConversationHandler.END
    
    # Delete the set
    result = db.delete_bulk_set(set_name)
    
    if result["success"]:
        deleted = result["deleted_set"]
        msg = (
            f"✅ <b>Bulk Set Deleted Successfully</b>\n\n"
            f"📦 Set: {deleted['name']}\n"
            f"🎯 Target: {deleted['target_id']}\n"
            f"📊 Deleted: {deleted['total_serials']} serials, {deleted['total_rules']} rules"
        )
    else:
        msg = f"❌ <b>Failed to Delete</b>\n\n{result['error']}"
    
    await update.message.reply_text(msg, parse_mode='HTML')
    
    # Clear context
    context.user_data.pop('delete_set_name', None)
    
    return ConversationHandler.END


async def cancel_delete(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Cancel bulk delete operation"""
    context.user_data.pop('delete_set_name', None)
    await update.message.reply_text("❌ Bulk delete cancelled")
    return ConversationHandler.END


async def handle_bulk_file_upload(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle uploaded bulk rule file (NEW)"""
    user_id = update.effective_user.id
    
    if not is_authorized(user_id, AUTHORIZED_USERS):
        return
    
    message = update.message
    
    # Check if document exists
    if not message.document:
        return
    
    # Check file extension
    file_name = message.document.file_name
    if not file_name.endswith('.txt'):
        await message.reply_text(
            "❌ Invalid file type. Please upload a .txt file\n\n"
            "Use /bulk_add to see format",
            parse_mode='HTML'
        )
        return
    
    try:
        # Download file
        file = await context.bot.get_file(message.document.file_id)
        file_bytes = await file.download_as_bytearray()
        file_content = file_bytes.decode('utf-8')
        
        # Parse file
        parse_result = parse_bulk_file(file_content)
        
        if not parse_result["success"]:
            # Format errors
            error_msg = "❌ <b>File Validation Failed</b>\n\n"
            for error in parse_result["errors"][:10]:  # Show max 10 errors
                error_msg += f"• {error}\n"
            
            if len(parse_result["errors"]) > 10:
                error_msg += f"\n... and {len(parse_result['errors']) - 10} more errors"
            
            await message.reply_text(error_msg, parse_mode='HTML')
            return
        
        data = parse_result["data"]
        
        # Check if set already exists
        existing = db.get_bulk_set_by_name(data["set_name"])
        if existing:
            await message.reply_text(
                f"⚠️ Bulk set '<b>{data['set_name']}</b>' already exists\n\n"
                f"Delete it first with:\n"
                f"<code>/bulk_delete {data['set_name']}</code>",
                parse_mode='HTML'
            )
            return
        
        # Add to database
        result = db.add_bulk_set(
            set_name=data["set_name"],
            target_id=data["target_id"],
            target_type=data["target_type"],
            serials=data["serials"],
            topic_id=data["topic_id"],
            added_by=user_id
        )
        
        if result["success"]:
            # Calculate stats
            total_serials = len(data["serials"])
            total_rules = sum(len(qualities) for qualities in data["serials"].values())
            
            # Success message with details
            msg = (
                f"✅ <b>Bulk Set Created Successfully!</b>\n\n"
                f"📦 Set: <b>{data['set_name']}</b>\n"
                f"🎯 Target: {data['target_id']} ({data['target_type']})\n"
            )
            
            if data["topic_id"]:
                msg += f"💬 Topic: {data['topic_id']}\n"
            
            msg += f"📊 {total_serials} serials, {total_rules} quality rules\n\n"
            msg += "<b>Processing:</b>\n"
            
            # Show serial list
            for serial_name, qualities in list(data["serials"].items())[:5]:
                msg += f"✅ {serial_name} ({len(qualities)} qualities)\n"
            
            if total_serials > 5:
                msg += f"... and {total_serials - 5} more serials\n"
            
            msg += f"\n<b>Total: {total_rules}/{total_rules} rules added successfully</b>"
            
            await message.reply_text(msg, parse_mode='HTML')
            
            logger.info(f"✅ Bulk set created: {data['set_name']} ({total_serials} serials, {total_rules} rules)")
        else:
            await message.reply_text(
                f"❌ <b>Failed to Create Bulk Set</b>\n\n{result['error']}",
                parse_mode='HTML'
            )
    
    except Exception as e:
        logger.error(f"Bulk file upload error: {e}")
        await message.reply_text(
            f"❌ <b>File Processing Error</b>\n\n{str(e)}",
            parse_mode='HTML'
        )


async def teach_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /teach command - manually specify video info"""
    user_id = update.effective_user.id
    
    if not is_authorized(user_id, AUTHORIZED_USERS):
        await update.message.reply_text("❌ Unauthorized")
        return
    
    # Check if command has arguments
    if not context.args:
        await update.message.reply_text(
            "❌ <b>Invalid Format</b>\n\n"
            "<b>Usage:</b>\n"
            "<code>/teach &lt;serial&gt; | &lt;episode&gt; | &lt;quality&gt;</code>\n\n"
            "<b>Example:</b>\n"
            "<code>/teach Jyotsna Ek Unsuni Paheli | E71 | 360p</code>\n\n"
            "Use this command when bot sends undetected video notification",
            parse_mode='HTML'
        )
        return
    
    # Join all arguments and parse
    full_text = ' '.join(context.args)
    parts = [p.strip() for p in full_text.split('|')]
    
    if len(parts) != 3:
        await update.message.reply_text(
            "❌ <b>Invalid Format</b>\n\n"
            "Format: <code>/teach serial | episode | quality</code>\n\n"
            "Example: <code>/teach Kusum | S01E193 | 1080p</code>",
            parse_mode='HTML'
        )
        return
    
    serial, episode, quality = parts[0], parts[1], parts[2]
    
    # Get latest pending video
    pending = db.get_latest_pending_video(MONITORING_GROUP_ID)
    
    if not pending:
        await update.message.reply_text(
            "⚠️ <b>No Pending Video Found</b>\n\n"
            "Please use this command immediately after receiving undetected video notification",
            parse_mode='HTML'
        )
        return
    
    # Check if already forwarded (duplicate check)
    if db.is_duplicate(serial, episode, quality):
        await update.message.reply_text(
            f"⏭️ <b>Duplicate Video</b>\n\n"
            f"This video was already forwarded:\n"
            f"📺 {serial} | 📀 {episode} | 🎨 {quality}",
            parse_mode='HTML'
        )
        db.mark_pending_processed(str(pending['_id']))
        return
    
    # Collect all forwarding targets
    forwarding_targets = []
    
    # Find matching normal rules
    normal_rules = db.find_matching_rules(serial, quality)
    for rule in normal_rules:
        forwarding_targets.append({
            "target_id": rule["target_id"],
            "target_type": rule["target_type"],
            "topic_id": rule.get("topic_id"),
            "source": "normal_rule"
        })
    
    # Find matching bulk rules
    bulk_matches = db.find_matching_bulk_rules(serial, quality)
    for match in bulk_matches:
        forwarding_targets.append({
            "target_id": match["target_id"],
            "target_type": match["target_type"],
            "topic_id": match.get("topic_id"),
            "source": f"bulk:{match['set_name']}"
        })
    
    if not forwarding_targets:
        await update.message.reply_text(
            f"⚠️ <b>No Rules Found</b>\n\n"
            f"📺 Serial: {serial}\n"
            f"🎨 Quality: {quality}\n\n"
            f"Add a rule first:\n"
            f"<code>/add_rule {serial} {quality} CHANNEL_ID</code>",
            parse_mode='HTML'
        )
        return
    
    try:
        # Rename caption
        new_caption = rename_caption(pending['caption'])
        
        # Forward to all targets
        forwarded_count = 0
        target_ids = []
        
        for target in forwarding_targets:
            try:
                # FIXED: Only use message_thread_id for topics
                forward_params = {
                    "chat_id": target["target_id"],
                    "video": pending['file_id'],
                    "caption": new_caption,
                    "parse_mode": 'HTML'
                }
                
                # Only add message_thread_id if this target is a topic
                if target["target_type"] == "topic" and target.get("topic_id"):
                    forward_params["message_thread_id"] = int(target["topic_id"])
                
                await context.bot.send_video(**forward_params)
                
                forwarded_count += 1
                target_ids.append(target["target_id"])
                logger.info(f"✅ Taught video forwarded to {target['target_id']} ({target['source']})")
            except Exception as e:
                error_msg = str(e)
                logger.error(f"❌ Failed to forward to {target['target_id']}: {error_msg}")
                
                # NEW: Send error notification to channel
                await notify_forward_error(
                    context,
                    target["target_id"],
                    error_msg,
                    serial=serial,
                    quality=quality
                )
        
        if forwarded_count > 0:
            # Mark as forwarded
            db.mark_forwarded(serial, episode, quality, target_ids)
            db.mark_pending_processed(str(pending['_id']))
            
            session_stats["videos_forwarded"] += forwarded_count
            session_stats["taught_videos"] += 1
            
            # NEW: Update daily stats
            if daily_stats:
                await daily_stats.update_stats_on_forward(serial, quality)
            
            await update.message.reply_text(
                f"✅ <b>Video Forwarded Successfully</b>\n\n"
                f"📺 Serial: {serial}\n"
                f"📀 Episode: {episode}\n"
                f"🎨 Quality: {quality}\n"
                f"🎯 Forwarded to: {forwarded_count} destination(s)",
                parse_mode='HTML'
            )
        else:
            await update.message.reply_text(
                "❌ <b>All Forwards Failed</b>\n\nCheck bot permissions in target channels",
                parse_mode='HTML'
            )
        
    except Exception as e:
        logger.error(f"Teach forward error: {e}")
        await update.message.reply_text(
            f"❌ <b>Failed to Forward</b>\n\n{str(e)}",
            parse_mode='HTML'
        )


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /stats command (UPDATED)"""
    user_id = update.effective_user.id
    
    if not is_authorized(user_id, AUTHORIZED_USERS):
        await update.message.reply_text("❌ Unauthorized")
        return
    
    db_stats = db.get_stats()
    health = db.health_check()
    
    health_emoji = "✅" if health["status"] == "healthy" else "⚠️"
    
    msg = (
        f"📊 <b>Bot Statistics</b>\n\n"
        f"<b>Database:</b>\n"
        f"📋 Normal Rules: {db_stats['total_rules']}\n"
        f"📦 Bulk Sets: {db_stats['total_bulk_sets']}\n"
        f"📊 Bulk Rules: {db_stats['total_bulk_rules']}\n"
        f"📼 Total Forwarded: {db_stats['total_forwarded']}\n"
        f"{health_emoji} Status: {health['status'].title()}\n\n"
        f"<b>Current Session:</b>\n"
        f"✅ Forwarded: {session_stats['videos_forwarded']}\n"
        f"🎯 Default Forwards: {session_stats['default_forwards']}\n"
        f"⏭️ Skipped (Duplicate): {session_stats['videos_skipped']}\n"
        f"⚠️ Unmatched: {session_stats['unmatched_videos']}\n"
        f"🎓 Taught Manually: {session_stats['taught_videos']}"
    )
    
    await update.message.reply_text(msg, parse_mode='HTML')


# ==================== VIDEO HANDLER (UPDATED) ====================

async def handle_video(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle all video messages from monitoring group (UPDATED with universal forward)"""
    global session_stats
    
    try:
        message = update.message
        
        # CRITICAL FIX: Null safety checks
        if not message or not message.chat or not message.video:
            return
        
        # Only process from monitoring group
        if message.chat.id != MONITORING_GROUP_ID:
            return
        
        # Check caption
        if not message.caption:
            logger.debug("Video without caption - skipped")
            return
        
        caption = message.caption
        logger.info(f"📼 Processing video: {caption[:50]}...")
        
        # ==================== STEP 1: UNIVERSAL DEFAULT FORWARD ====================
        try:
            # Rename caption
            new_caption = rename_caption(caption)
            
            # Forward to default target (ALWAYS)
            # FIXED: Only use message_thread_id for topics, NOT for groups
            forward_params = {
                "chat_id": DEFAULT_TARGET_ID,
                "video": message.video.file_id,
                "caption": new_caption,
                "parse_mode": 'HTML'
            }
            
            # Only add message_thread_id if target is a topic
            if DEFAULT_TARGET_TYPE == "topic" and DEFAULT_TOPIC_ID:
                forward_params["message_thread_id"] = int(DEFAULT_TOPIC_ID)
            
            await context.bot.send_video(**forward_params)
            
            session_stats["default_forwards"] += 1
            logger.info(f"✅ Default forward to {DEFAULT_TARGET_ID} ({DEFAULT_TARGET_TYPE})")
            
        except Exception as default_error:
            error_msg = str(default_error)
            logger.error(f"❌ Default forward failed: {error_msg}")
            
            # NEW: Send default forward error to notification channel
            await notify_forward_error(
                context,
                DEFAULT_TARGET_ID,
                error_msg,
                serial=None,
                quality=None
            )
            
            # Continue to rule-based forwarding even if default fails
        
        # ==================== STEP 2: EXTRACT INFO & RULE-BASED FORWARD ====================
        
        # Extract serial, episode, quality
        info = extract_serial_quality(caption)
        
        if not info:
            logger.warning("❌ Could not extract info from caption")
            session_stats["unmatched_videos"] += 1
            
            # Save as pending and notify users
            video_id = db.save_pending_video(
                caption=caption,
                file_id=message.video.file_id,
                from_chat_id=message.chat.id,
                message_id=message.message_id
            )
            
            if video_id:
                await notify_undetected(context, caption, video_id)
            return
        
        serial = info["serial"]
        episode = info["episode"]
        quality = info["quality"]
        
        logger.info(f"🔍 Detected: {serial} | {episode} | {quality}")
        
        # Check if already forwarded (duplicate check with fallback)
        if db.is_duplicate(serial, episode, quality):
            logger.info(f"⏭️ Duplicate detected - skipping rule-based forward")
            session_stats["videos_skipped"] += 1
            
            # NEW: Send duplicate notification to channel
            await notify_duplicate(context, serial, episode, quality, caption)
            
            return
        
        # Collect all matching targets (normal rules + bulk rules)
        forwarding_targets = []
        
        # Find matching normal rules
        normal_rules = db.find_matching_rules(serial, quality)
        for rule in normal_rules:
            forwarding_targets.append({
                "target_id": rule["target_id"],
                "target_type": rule["target_type"],
                "topic_id": rule.get("topic_id"),
                "source": "normal_rule"
            })
        
        # Find matching bulk rules
        bulk_matches = db.find_matching_bulk_rules(serial, quality)
        for match in bulk_matches:
            forwarding_targets.append({
                "target_id": match["target_id"],
                "target_type": match["target_type"],
                "topic_id": match.get("topic_id"),
                "source": f"bulk:{match['set_name']}"
            })
        
        if not forwarding_targets:
            logger.warning(f"⚠️ No rules found for {serial} {quality}")
            session_stats["unmatched_videos"] += 1
            await notify_unmatched(context, serial, episode, quality, caption)
            return
        
        # Forward to all matching targets
        forwarded_count = 0
        target_ids = [DEFAULT_TARGET_ID]  # Include default target in tracking
        
        for target in forwarding_targets:
            try:
                # FIXED: Only use message_thread_id for topics
                forward_params = {
                    "chat_id": target["target_id"],
                    "video": message.video.file_id,
                    "caption": new_caption,
                    "parse_mode": 'HTML'
                }
                
                # Only add message_thread_id if this target is a topic
                if target["target_type"] == "topic" and target.get("topic_id"):
                    forward_params["message_thread_id"] = int(target["topic_id"])
                
                await context.bot.send_video(**forward_params)
                
                forwarded_count += 1
                target_ids.append(target["target_id"])
                logger.info(f"✅ Forwarded to {target['target_id']} ({target['source']})")
                
            except Exception as forward_error:
                error_msg = str(forward_error)
                logger.error(f"❌ Forward failed to {target['target_id']}: {error_msg}")
                
                # NEW: Send error notification to channel
                await notify_forward_error(
                    context, 
                    target["target_id"], 
                    error_msg,
                    serial=serial,
                    quality=quality
                )
        
        # Mark as forwarded (best effort - don't fail if DB down)
        if forwarded_count > 0:
            session_stats["videos_forwarded"] += forwarded_count
            db.mark_forwarded(serial, episode, quality, target_ids)
            
            # NEW: Update daily stats
            if daily_stats:
                await daily_stats.update_stats_on_forward(serial, quality)
        
    except Exception as e:
        logger.error(f"❌ Video handler error: {e}", exc_info=True)


async def notify_undetected(context, caption, video_id):
    """Send notification for videos that couldn't be detected (TO CHANNEL)"""
    try:
        # Truncate caption if too long
        display_caption = caption if len(caption) < 200 else caption[:200] + "..."
        
        msg = (
            f"⚠️ <b>Unable to Detect Video Info</b>\n\n"
            f"🔍 <b>Caption:</b>\n<code>{display_caption}</code>\n\n"
            f"❓ <b>Action Required:</b>\n"
            f"Use /teach command to manually specify video details\n\n"
            f"<b>Example:</b>\n"
            f"<code>/teach Jyotsna Ek Unsuni Paheli | E71 | 360p</code>\n\n"
            f"Or ignore if not needed."
        )
        
        # Send to notification channel
        try:
            await context.bot.send_message(
                chat_id=NOTIFICATION_CHANNEL_ID,
                text=msg,
                parse_mode='HTML'
            )
            logger.info(f"✅ Undetected notification sent to channel {NOTIFICATION_CHANNEL_ID}")
        except Exception as e:
            logger.error(f"Failed to send undetected notification to channel: {e}")
        
    except Exception as e:
        logger.error(f"Undetected notification error: {e}")


async def notify_unmatched(context, serial, episode, quality, caption):
    """Send notification about unmatched video (TO CHANNEL)"""
    try:
        # Truncate caption if too long
        display_caption = caption if len(caption) < 300 else caption[:300] + "..."
        
        msg = (
            f"⚠️ <b>Unmatched Video Detected</b>\n\n"
            f"🔍 <b>Caption:</b>\n<code>{display_caption}</code>\n\n"
            f"💡 <b>Detected Info:</b>\n"
            f"📺 Serial: <b>{serial}</b>\n"
            f"📀 Episode: <b>{episode}</b>\n"
            f"🎨 Quality: <b>{quality}</b>\n\n"
            f"➕ <b>Add Rule:</b>\n"
            f"<code>/add_rule {serial} {quality} YOUR_CHANNEL_ID</code>\n\n"
            f"Or use topic link:\n"
            f"<code>/add_rule {serial} {quality} https://t.me/c/...</code>"
        )
        
        # Send to notification channel
        try:
            await context.bot.send_message(
                chat_id=NOTIFICATION_CHANNEL_ID,
                text=msg,
                parse_mode='HTML'
            )
            logger.info(f"✅ Unmatched notification sent to channel {NOTIFICATION_CHANNEL_ID}")
        except Exception as e:
            logger.error(f"Failed to send unmatched notification to channel: {e}")
        
    except Exception as e:
        logger.error(f"Notification error: {e}")


async def notify_duplicate(context, serial, episode, quality, caption):
    """Send notification about duplicate video (TO CHANNEL)"""
    try:
        # Truncate caption if too long
        display_caption = caption if len(caption) < 200 else caption[:200] + "..."
        
        msg = (
            f"⏭️ <b>Duplicate Video Skipped</b>\n\n"
            f"📺 Serial: <b>{serial}</b>\n"
            f"📀 Episode: <b>{episode}</b>\n"
            f"🎨 Quality: <b>{quality}</b>\n\n"
            f"🔍 <b>Caption:</b>\n<code>{display_caption}</code>\n\n"
            f"ℹ️ This video was already forwarded previously.\n"
            f"Rule-based forwarding was skipped to prevent duplicates."
        )
        
        # Send to notification channel
        try:
            await context.bot.send_message(
                chat_id=NOTIFICATION_CHANNEL_ID,
                text=msg,
                parse_mode='HTML'
            )
            logger.info(f"✅ Duplicate notification sent to channel {NOTIFICATION_CHANNEL_ID}")
        except Exception as e:
            logger.error(f"Failed to send duplicate notification to channel: {e}")
        
    except Exception as e:
        logger.error(f"Duplicate notification error: {e}")


async def notify_forward_error(context, target_id, error_message, serial=None, quality=None):
    """Send notification about forward errors (TO CHANNEL)"""
    try:
        msg = (
            f"❌ <b>Forward Error</b>\n\n"
            f"🎯 Target: <code>{target_id}</code>\n"
        )
        
        if serial and quality:
            msg += f"📺 Serial: <b>{serial}</b>\n"
            msg += f"🎨 Quality: <b>{quality}</b>\n\n"
        
        msg += f"❗ <b>Error:</b>\n<code>{error_message}</code>\n\n"
        
        # Provide helpful suggestions
        if "Message thread not found" in error_message:
            msg += "💡 <b>Solution:</b> Topic ID is invalid or topic was deleted"
        elif "bot was kicked" in error_message or "Forbidden" in error_message:
            msg += "💡 <b>Solution:</b> Bot was removed from target. Re-add bot as admin"
        elif "not enough rights" in error_message:
            msg += "💡 <b>Solution:</b> Bot needs admin rights in target"
        elif "getaddrinfo failed" in error_message or "ConnectError" in error_message:
            msg += "💡 <b>Solution:</b> Network connection issue. Will retry automatically"
        
        # Send to notification channel
        try:
            await context.bot.send_message(
                chat_id=NOTIFICATION_CHANNEL_ID,
                text=msg,
                parse_mode='HTML'
            )
        except Exception as e:
            logger.error(f"Failed to send error notification to channel: {e}")
        
    except Exception as e:
        logger.error(f"Error notification error: {e}")

# ==================== CHANNEL MEMBER HANDLER ====================

async def bot_added_to_channel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle when bot is added to a channel/group/supergroup (FIXED - All types supported)"""
    try:
        chat_member_update = update.my_chat_member
        
        # Check if this is a channel, supergroup, or group
        if chat_member_update.chat.type not in ["channel", "supergroup", "group"]:
            return
        
        # Get old and new status
        old_status = chat_member_update.old_chat_member.status
        new_status = chat_member_update.new_chat_member.status
        
        logger.info(f"Chat status change: {old_status} → {new_status}")
        
        # Bot was added or promoted to admin (or just added as member in groups)
        if new_status in [ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.MEMBER]:
            
            chat = chat_member_update.chat
            chat_id = chat.id
            chat_title = chat.title or "Unknown Chat"
            chat_type = chat.type  # "channel", "supergroup", or "group"
            chat_username = f"@{chat.username}" if chat.username else "Private"
            
            logger.info(f"Bot added to {chat_type}: {chat_title} ({chat_id})")
            
            # Check if bot is admin
            try:
                bot_member = await context.bot.get_chat_member(chat_id, context.bot.id)
                is_admin = bot_member.status == ChatMemberStatus.ADMINISTRATOR
            except Exception as e:
                logger.error(f"Failed to check admin status: {e}")
                is_admin = False
            
            # Prepare appropriate message based on chat type
            type_emoji = {
                "channel": "📢",
                "supergroup": "👥",
                "group": "👥"
            }
            
            emoji = type_emoji.get(chat_type, "💬")
            
            if is_admin:
                msg = (
                    f"✅ <b>Bot Added Successfully!</b>\n\n"
                    f"{emoji} <b>Type:</b> {chat_type.title()}\n"
                    f"📺 <b>Name:</b> {chat_title}\n"
                    f"🔗 <b>Username:</b> {chat_username}\n"
                    f"🆔 <b>Chat ID:</b> <code>{chat_id}</code>\n\n"
                    f"✅ <b>Status:</b> Admin (Can forward videos)\n\n"
                    f"💡 <b>Use this ID in commands:</b>\n"
                    f"<code>/add_rule SerialName Quality {chat_id}</code>\n\n"
                )
                
                # For supergroups, mention topics
                if chat_type == "supergroup":
                    msg += (
                        f"💬 <b>For Topics:</b>\n"
                        f"1. Open topic in app\n"
                        f"2. Copy topic link\n"
                        f"3. Use: <code>/add_rule Serial Quality [topic_link]</code>\n\n"
                    )
                
                msg += f"<i>This message will auto-delete in 60 seconds</i>"
            else:
                msg = (
                    f"⚠️ <b>Bot Added but NOT Admin!</b>\n\n"
                    f"{emoji} <b>Type:</b> {chat_type.title()}\n"
                    f"📺 <b>Name:</b> {chat_title}\n"
                    f"🆔 <b>Chat ID:</b> <code>{chat_id}</code>\n\n"
                    f"❌ <b>Status:</b> Member (Cannot forward)\n\n"
                    f"💡 <b>Fix:</b> Promote bot to admin with:\n"
                    f"• Post messages permission\n"
                    f"• Manage topics (for forums)\n\n"
                    f"<i>This message will auto-delete in 60 seconds</i>"
                )
            
            # Send message to chat
            try:
                sent_msg = await context.bot.send_message(
                    chat_id=chat_id,
                    text=msg,
                    parse_mode='HTML'
                )
                
                logger.info(f"✅ Chat ID message sent to: {chat_id}")
                
                # Also notify authorized users
                notify_msg = (
                    f"🔔 <b>Bot Added to New Chat</b>\n\n"
                    f"{emoji} <b>Type:</b> {chat_type.title()}\n"
                    f"📺 <b>Name:</b> {chat_title}\n"
                    f"🆔 <b>ID:</b> <code>{chat_id}</code>\n"
                    f"👤 <b>Admin:</b> {'Yes ✅' if is_admin else 'No ❌'}"
                )
                
                for admin_id in AUTHORIZED_USERS:
                    try:
                        await context.bot.send_message(
                            chat_id=admin_id,
                            text=notify_msg,
                            parse_mode='HTML'
                        )
                    except:
                        pass
                
                # Schedule auto-delete after 60 seconds
                await asyncio.sleep(CHANNEL_ID_DISPLAY_DURATION)
                
                try:
                    await context.bot.delete_message(
                        chat_id=chat_id,
                        message_id=sent_msg.message_id
                    )
                    logger.info(f"✅ Message deleted from chat: {chat_id}")
                except Exception as del_err:
                    logger.warning(f"Failed to delete message: {del_err}")
                
            except Exception as e:
                logger.error(f"Failed to send message to chat: {e}")
                
                # If can't send to chat, at least notify admins
                error_msg = (
                    f"⚠️ <b>Bot Added but Can't Send Message</b>\n\n"
                    f"{emoji} <b>Type:</b> {chat_type.title()}\n"
                    f"📺 <b>Name:</b> {chat_title}\n"
                    f"🆔 <b>ID:</b> <code>{chat_id}</code>\n\n"
                    f"❌ Error: {str(e)}\n\n"
                    f"💡 Bot may need admin rights to send messages"
                )
                
                for admin_id in AUTHORIZED_USERS:
                    try:
                        await context.bot.send_message(
                            chat_id=admin_id,
                            text=error_msg,
                            parse_mode='HTML'
                        )
                    except:
                        pass
        
    except Exception as e:
        logger.error(f"Bot added handler error: {e}", exc_info=True)


# ==================== ERROR HANDLER ====================

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    """Global error handler"""
    error_msg = str(context.error)
    logger.error(f"❌ Error: {error_msg}")
    
    # Send critical errors to notification channel
    try:
        msg = (
            f"🚨 <b>Critical Bot Error</b>\n\n"
            f"❗ <b>Error:</b>\n<code>{error_msg}</code>\n\n"
            f"⏰ Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        )
        
        await context.bot.send_message(
            chat_id=NOTIFICATION_CHANNEL_ID,
            text=msg,
            parse_mode='HTML'
        )
    except:
        pass  # Don't fail if notification fails


# ==================== HEALTH CHECK ====================

async def periodic_health_check(application):
    """Periodic database health check"""
    
    while True:
        try:
            await asyncio.sleep(HEALTH_CHECK_INTERVAL)
            
            health = db.health_check()
            
            if health["status"] == "unhealthy":
                logger.error(f"⚠️ Database health check failed: {health['message']}")
                
                # NEW: Send to notification channel instead of users
                try:
                    await application.bot.send_message(
                        chat_id=NOTIFICATION_CHANNEL_ID,
                        text=f"⚠️ <b>Database Connection Issue</b>\n\n"
                             f"⏰ Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                             f"📊 Status: {health['status']}\n"
                             f"❗ Message: {health['message']}\n\n"
                             f"ℹ️ Bot is still running but may miss some operations.",
                        parse_mode='HTML'
                    )
                except Exception as e:
                    logger.error(f"Failed to send health check alert: {e}")
            else:
                logger.debug("✅ Database health check passed")
                
        except Exception as e:
            logger.error(f"Health check error: {e}")


# ==================== BOT INITIALIZATION ====================

async def post_init(application: Application):
    """Initialize bot commands and start health check after startup"""
    global daily_stats  # NEW
    
    try:
        # Set bot commands
        commands = BOT_COMMANDS
        await application.bot.set_my_commands(commands)
        logger.info("✅ Bot commands registered for autocomplete")
        
        # Start health check task
        asyncio.create_task(periodic_health_check(application))
        logger.info("✅ Health check task started")
        
        # NEW: Start daily stats scheduler
        daily_stats = DailyStatsManager(db, application.bot, NOTIFICATION_CHANNEL_ID)
        asyncio.create_task(daily_stats.start())
        logger.info("✅ Daily stats scheduler started")
        
    except Exception as e:
        logger.error(f"Failed to initialize: {e}")


# ==================== MAIN APPLICATION ====================

def main():
    """Main application entry point"""
    global db
    
    logger.info("=" * 70)
    logger.info("🚀 SERIAL VIDEO ORGANIZER BOT - PRODUCTION MODE")
    logger.info("=" * 70)
    
    # Initialize database
    try:
        db = Database()
    except Exception as e:
        logger.error(f"Failed to initialize database: {e}")
        return
    
    # Build application
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()
    
    # Add command handlers
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("add_rule", add_rule_command))
    app.add_handler(CommandHandler("list_rules", list_rules_command))
    app.add_handler(CommandHandler("delete_rule", delete_rule_command))
    app.add_handler(CommandHandler("bulk_add", bulk_add_command))
    app.add_handler(CommandHandler("bulk_list", bulk_list_command))
    app.add_handler(CommandHandler("bulk_view", bulk_view_command))
    app.add_handler(CommandHandler("teach", teach_command))
    app.add_handler(CommandHandler("stats", stats_command))
    
        # Conversation handler for bulk delete confirmation
    bulk_delete_conv = ConversationHandler(
        entry_points=[CommandHandler("bulk_delete", bulk_delete_command)],
        states={
            CONFIRM_DELETE: [MessageHandler(filters.TEXT & ~filters.COMMAND, confirm_bulk_delete)]
        },
        fallbacks=[CommandHandler("cancel", cancel_delete)],
        conversation_timeout=60  # 60 seconds timeout
    )
    
    app.add_handler(bulk_delete_conv)
    
    # Add file upload handler for bulk rules
    app.add_handler(MessageHandler(filters.Document.TXT, handle_bulk_file_upload))
    
    # Add video handler
    app.add_handler(MessageHandler(filters.VIDEO, handle_video))
    
    # Add channel member handler (bot added to channel)
    app.add_handler(ChatMemberHandler(bot_added_to_channel, ChatMemberHandler.MY_CHAT_MEMBER))
    
    # Add callback query handlers
    from telegram.ext import CallbackQueryHandler
    
    # Stats pagination
    app.add_handler(CallbackQueryHandler(
        lambda update, context: daily_stats.handle_pagination_callback(update, context),
        pattern="^stats_page:"
    ))
    
    # List pagination (rules & bulk sets)
    app.add_handler(CallbackQueryHandler(
        lambda update, context: list_manager.handle_list_callback(update, context, db),
        pattern="^list:"
    ))
    
    # Add error handler
    app.add_error_handler(error_handler)
    
    logger.info("✅ Bot handlers registered")
    logger.info(f"👁️ Monitoring group: {MONITORING_GROUP_ID}")
    logger.info(f"🎯 Default target: {DEFAULT_TARGET_ID} ({DEFAULT_TARGET_TYPE})")
    logger.info(f"📢 Notification channel: {NOTIFICATION_CHANNEL_ID}")
    logger.info(f"👥 Authorized users: {len(AUTHORIZED_USERS)}")
    logger.info(f"🏥 Health check interval: {HEALTH_CHECK_INTERVAL}s")
    logger.info("=" * 70)
    logger.info("🟢 Bot is running... Press Ctrl+C to stop")
    logger.info("=" * 70)
    
    # Start bot
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=False)


if __name__ == "__main__":
    main()