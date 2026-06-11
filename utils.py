import re
import logging

logger = logging.getLogger(__name__)


def extract_serial_quality(caption):
    """
    Extract serial name, episode, and quality from caption

    Args:
        caption (str): Video caption

    Returns:
        dict: {"serial": "Kusum", "episode": "S01E193", "quality": "1080p"}
              Returns None if extraction fails
    """
    if not caption:
        return None

    try:
        # FIX: Clean double-p quality format (360pp → 360p)
        caption = re.sub(r"(\d{3,4})pp\b", r"\1p", caption, flags=re.IGNORECASE)

        # Default episode patterns (priority order)
        EPISODE_PATTERNS = [
            r"(S\d+E\d+)",  # S01E71
            r"\.(E\d+)\.",  # .E71.
            r"\.(EP\d+)\.",  # .EP71.
            r"\.Episode\.(\d+)\.",  # .Episode.71.
        ]

        episode = None
        episode_pos = -1

        # Try each pattern
        for pattern in EPISODE_PATTERNS:
            episode_match = re.search(pattern, caption, re.IGNORECASE)
            if episode_match:
                episode = episode_match.group(1)
                episode_pos = episode_match.start()
                break

        if not episode:
            return None

        # Extract serial name (everything before episode)
        serial_part = caption[:episode_pos]
        # Remove dots and clean up
        serial_name = re.sub(r"[._]+", " ", serial_part).strip()

        if not serial_name:
            return None

        # Extract quality (1080p, 720p, 480p, 360p, 2160p)
        quality_match = re.search(r"\b(\d{3,4}p)\b", caption, re.IGNORECASE)
        if not quality_match:
            return None

        quality = quality_match.group(1)

        return {"serial": serial_name, "episode": episode, "quality": quality}

    except Exception as e:
        logger.error(f"Extraction error: {e}")
        return None


def rename_caption(cap):
    """
    Process and clean video captions by removing quality indicators

    Args:
        cap (str): Original caption text

    Returns:
        str: Cleaned caption with quality tags removed
    """
    if not cap:
        return None

    try:
        # Extract file extension
        ext_match = re.search(r"(\.\w+)$", cap)
        ext = ext_match.group(1) if ext_match else ".mp4"
        cap = cap.replace(ext, "")

        # Pattern list for quality indicators to remove
        patterns = [
            r"\.Bn\.mp4a\.\d+kbps\.",
            r"\.mp4a\.\d+kbps\.",
            r"\.Bna\.\d+kbps\.",
            r"\.(JioHotstar|DSNP|SUNNXT|ZEE5|SonyLiv|SunNXT)\.",
            r"\.WEB-DL\.",
            r"\.Web\.Dl\.",
            r"\.(Bengali|Tamil|Bn|Ben|MULTi)\.",
            r"\.AAC\.\d+\.\d+\.",
            r"\.AAC2\.\d+\.",
            r"\.x264\.",
            r"\.H\.264\.",
            r"\.Alamin\.",
            r"\.TvShowHub\.",
        ]

        # Remove all matching patterns
        for p in patterns:
            cap = re.sub(p, ".", cap, flags=re.IGNORECASE)

        # Replace last dot-separated section with bot username
        parts = cap.split(".")
        if parts and parts[-1]:
            parts[-1] = "@SBRipssbot"

        cap = ".".join(parts)
        cap = re.sub(r"\.+", " ", cap)
        cap = re.sub(r"\s+", " ", cap).strip()
        cap = cap + ext

        return cap

    except Exception as e:
        logger.error(f"Rename error: {e}")
        return cap


def is_authorized(user_id, authorized_users):
    """Check if user is authorized"""
    return user_id in authorized_users


def parse_bulk_file(file_content):
    """
    Parse bulk rule file content (UPDATED - supports topic links)
    
    Expected formats:
    
    Format 1 - Channel/Group:
    SET_NAME: Channel_Hindi_Serials
    TARGET_ID: -1001234567890
    TARGET_TYPE: channel
    
    Format 2 - Topic (with IDs):
    SET_NAME: Group_Topic_Shows
    TARGET_ID: -1003407178305
    TARGET_TYPE: topic
    TOPIC_ID: 2987
    
    Format 3 - Topic (with link):
    SET_NAME: Group_Topic_Shows
    TARGET: https://t.me/c/3407178305/2987
    
    Kusum: 720p, 1080p
    Mithai: 480p, 720p
    """
    errors = []
    serials = {}
    set_name = None
    target_id = None
    target_type = None
    topic_id = None
    
    try:
        lines = file_content.strip().split('\n')
        
        # Parse header
        for i, line in enumerate(lines):
            line = line.strip()
            
            # Skip empty lines and comments
            if not line or line.startswith("#"):
                continue
            
            # Parse header fields
            if line.startswith("SET_NAME:"):
                set_name = line.split(":", 1)[1].strip()
                if not set_name:
                    errors.append(f"Line {i+1}: SET_NAME is empty")
            
            elif line.startswith("TARGET:"):
                # Check if it's a topic link
                target_value = line.split(":", 1)[1].strip()
                if target_value.startswith("https://t.me/c/"):
                    try:
                        # Parse: https://t.me/c/3407178305/2987
                        link_parts = target_value.replace("https://t.me/c/", "").split("/")
                        if len(link_parts) == 2:
                            channel_numeric_id = link_parts[0]
                            topic_id = int(link_parts[1])
                            target_id = int(f"-100{channel_numeric_id}")
                            target_type = "topic"
                        else:
                            errors.append(f"Line {i+1}: Invalid topic link format")
                    except Exception as e:
                        errors.append(f"Line {i+1}: Failed to parse topic link - {str(e)}")
                else:
                    errors.append(f"Line {i+1}: TARGET must be a topic link (https://t.me/c/...)")
            
            elif line.startswith("TARGET_ID:"):
                try:
                    target_id = int(line.split(":", 1)[1].strip())
                except ValueError:
                    errors.append(f"Line {i+1}: TARGET_ID must be a number")
            
            elif line.startswith("TARGET_TYPE:"):
                target_type = line.split(":", 1)[1].strip().lower()
                if target_type not in ["channel", "group", "supergroup", "topic"]:
                    errors.append(f"Line {i+1}: TARGET_TYPE must be channel/group/supergroup/topic")
            
            elif line.startswith("TOPIC_ID:"):
                try:
                    topic_id = int(line.split(":", 1)[1].strip())
                except ValueError:
                    errors.append(f"Line {i+1}: TOPIC_ID must be a number")
            
            # Serial line (has colon but not a header)
            elif ":" in line and not any(line.startswith(h) for h in ["SET_NAME:", "TARGET:", "TARGET_ID:", "TARGET_TYPE:", "TOPIC_ID:"]):
                parts = line.split(":", 1)
                serial_name = parts[0].strip()
                qualities_str = parts[1].strip()
                
                if not serial_name:
                    errors.append(f"Line {i+1}: Serial name is empty")
                    continue
                
                # Parse qualities
                qualities = [q.strip().lower() for q in qualities_str.split(",") if q.strip()]
                
                if not qualities:
                    errors.append(f"Line {i+1}: No qualities specified for '{serial_name}'")
                    continue
                
                # Validate quality formats
                valid_qualities = []
                for q in qualities:
                    if re.match(r'^\d{3,4}p$', q):
                        valid_qualities.append(q)
                    else:
                        errors.append(f"Line {i+1}: Invalid quality format '{q}' (should be like 720p)")
                
                if valid_qualities:
                    serials[serial_name] = valid_qualities
        
        # Validate required headers
        if not set_name:
            errors.append("SET_NAME is required")
        if target_id is None:
            errors.append("TARGET_ID or TARGET link is required")
        if not target_type:
            target_type = "channel"  # Default if not specified
        
        # Validate topic requirements
        if target_type == "topic" and topic_id is None:
            errors.append("TOPIC_ID is required when TARGET_TYPE is 'topic'")
        
        # Check if any serials parsed
        if not serials and not errors:
            errors.append("No serials found in file")
        
        # Return result
        if errors:
            return {
                "success": False,
                "data": None,
                "errors": errors
            }
        else:
            return {
                "success": True,
                "data": {
                    "set_name": set_name,
                    "target_id": target_id,
                    "target_type": target_type,
                    "topic_id": topic_id,
                    "serials": serials
                },
                "errors": []
            }
    
    except Exception as e:
        logger.error(f"Bulk file parse error: {e}")
        return {
            "success": False,
            "data": None,
            "errors": [f"File parsing failed: {str(e)}"]
        }


def generate_bulk_file_content(bulk_set):
    """
    Generate text file content from bulk set data (NEW)
    
    Args:
        bulk_set: MongoDB document
    
    Returns:
        str: Formatted file content
    """
    try:
        lines = []
        
        # Header
        lines.append(f"SET_NAME: {bulk_set.get('set_name', 'Unknown')}")
        lines.append(f"TARGET_ID: {bulk_set.get('target_id', 'Unknown')}")
        lines.append(f"TARGET_TYPE: {bulk_set.get('target_type', 'channel')}")
        
        if bulk_set.get('topic_id'):
            lines.append(f"TOPIC_ID: {bulk_set.get('topic_id')}")
        
        # Metadata
        created_at = bulk_set.get('created_at')
        if created_at:
            lines.append(f"CREATED: {created_at.strftime('%Y-%m-%d %H:%M:%S')}")
        
        lines.append(f"TOTAL_SERIALS: {bulk_set.get('total_serials', 0)}")
        lines.append(f"TOTAL_RULES: {bulk_set.get('total_rules', 0)}")
        lines.append("")  # Empty line separator
        
        # Serials
        serials = bulk_set.get('serials', {})
        for serial_name, qualities in sorted(serials.items()):
            qualities_str = ", ".join(qualities)
            lines.append(f"{serial_name}: {qualities_str}")
        
        return "\n".join(lines)
    
    except Exception as e:
        logger.error(f"Generate bulk file error: {e}")
        return f"Error generating file: {str(e)}"