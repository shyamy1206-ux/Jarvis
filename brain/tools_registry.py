"""Canonical JARVIS tool catalog with mandatory SAFE / CONFIRM_REQUIRED tags."""

from __future__ import annotations

from typing import Any

from shared.safety import SafetyGate, SafetyLevel, ToolSpec
from brain.tools_vision import build_look_at_screen_tool_spec


def build_default_tool_specs() -> dict[str, ToolSpec]:
    """Return all registered JARVIS tools across Brain, Windows PC, and Android."""
    specs = [
        # ---------------- Read-Only Screen Eyes (SAFE) ----------------
        build_look_at_screen_tool_spec(),
        # ---------------- Brain Memory Tools ----------------
        ToolSpec(
            name="get_current_time",
            description="Get the current local time and date in IST and UTC.",
            target="brain",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={"type": "object", "properties": {}, "required": []},
        ),
        ToolSpec(
            name="memory_save_fact",
            description="Save a user preference, name, or persistent fact in SQLite memory.",
            target="brain",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "key": {"type": "string", "description": "Short unique fact key."},
                    "value": {"type": "string", "description": "Value to remember."},
                    "category": {"type": "string", "description": "Category such as preference, contact, or note."},
                },
                "required": ["key", "value"],
            },
        ),
        ToolSpec(
            name="memory_recall_facts",
            description="Search or list remembered facts from SQLite memory.",
            target="brain",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Optional search query."},
                },
                "required": [],
            },
        ),
        ToolSpec(
            name="memory_delete_fact",
            description="Delete a stored fact from SQLite memory.",
            target="brain",
            safety_level=SafetyLevel.CONFIRM_REQUIRED,
            parameters_schema={
                "type": "object",
                "properties": {
                    "key": {"type": "string", "description": "Fact key to delete."},
                },
                "required": ["key"],
            },
        ),
        ToolSpec(
            name="send_phone_alert",
            description="Send an instant push notification alert to my phone via ntfy.",
            target="brain",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Short alert title."},
                    "message": {"type": "string", "description": "Alert message body (markdown supported)."},
                    "priority": {
                        "type": "integer",
                        "description": "Priority from 1 (min) to 5 (urgent). Default 3.",
                    },
                    "tags": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional ntfy emoji shortcode tags (e.g. ['bell', 'robot']).",
                    },
                },
                "required": ["message"],
            },
        ),
        ToolSpec(
            name="generate_presentation",
            description=(
                "Generate a PowerPoint (.pptx) presentation deck on the laptop in the background "
                "and notify the phone via ntfy with a private deep link to download over Tailscale "
                "and share on WhatsApp. Use this for requests like 'make a presentation/deck/slides "
                "on <topic> and send it to <name> on WhatsApp'."
            ),
            target="brain",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "Presentation topic."},
                    "num_slides": {
                        "type": "integer",
                        "description": "Total slide count including the title slide (3 to 12, default 6).",
                    },
                    "recipient_hint": {
                        "type": "string",
                        "description": "Optional recipient name to show on the phone share card (e.g. 'Rahul').",
                    },
                },
                "required": ["topic"],
            },
        ),
        ToolSpec(
            name="focus_set_mode",
            description="Enable or switch FocusSense focus rules mode.",
            target="brain",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "description": "Focus mode name (e.g. deep_focus, normal)."},
                    "enabled": {"type": "boolean", "description": "Whether focus mode is enabled."},
                },
            },
        ),
        ToolSpec(
            name="play_chime",
            description="Play a short non-intrusive ready chime sound.",
            target="brain",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "sound": {"type": "string", "description": "Chime preset name (e.g. ready)."},
                },
            },
        ),
        # ---------------- Windows PC Tools ----------------
        ToolSpec(
            name="pc_get_system_status",
            description="Read Windows PC CPU, memory, disk, battery, and active window info.",
            target="pc",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={"type": "object", "properties": {}, "required": []},
        ),
        ToolSpec(
            name="pc_open_app",
            description="Launch a desktop application on Windows (e.g., notepad, calculator, chrome, code).",
            target="pc",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "app_name": {"type": "string", "description": "Application executable or alias."},
                },
                "required": ["app_name"],
            },
        ),
        ToolSpec(
            name="pc_list_windows",
            description="List currently open top-level desktop window titles using pywinauto.",
            target="pc",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={"type": "object", "properties": {}, "required": []},
        ),
        ToolSpec(
            name="pc_focus_window",
            description="Bring an open Windows application window to the foreground by partial title.",
            target="pc",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "title_contains": {"type": "string", "description": "Substring of the window title."},
                },
                "required": ["title_contains"],
            },
        ),
        ToolSpec(
            name="pc_open_url",
            description="Open a web URL in the default Windows browser (payment/mailto URLs require confirmation).",
            target="pc",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "HTTP or HTTPS URL to open."},
                },
                "required": ["url"],
            },
        ),
        ToolSpec(
            name="pc_browser_navigate",
            description="Open a URL using Playwright browser automation and return page title and text snippet.",
            target="pc",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Target webpage URL."},
                },
                "required": ["url"],
            },
        ),
        ToolSpec(
            name="pc_set_volume",
            description="Adjust Windows master volume (mute, unmute, up, or down).",
            target="pc",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["mute", "up", "down"],
                        "description": "Volume adjustment action.",
                    },
                    "steps": {"type": "integer", "description": "Number of key press steps (1-20)."},
                },
                "required": ["action"],
            },
        ),
        ToolSpec(
            name="pc_take_screenshot",
            description="Capture a screenshot on the Windows PC using PyAutoGUI and return the saved file path.",
            target="pc",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "Optional filename without directory traversal."},
                },
                "required": [],
            },
        ),
        ToolSpec(
            name="pc_type_text",
            description="Type text into the currently focused Windows control using PyAutoGUI.",
            target="pc",
            safety_level=SafetyLevel.CONFIRM_REQUIRED,
            parameters_schema={
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Text to type."},
                    "press_enter": {"type": "boolean", "description": "Press Enter after typing."},
                },
                "required": ["text"],
            },
        ),
        ToolSpec(
            name="pc_run_powershell",
            description="Run a PowerShell command on Windows. Destructive or sensitive commands ALWAYS require confirmation.",
            target="pc",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "PowerShell command to execute."},
                },
                "required": ["command"],
            },
        ),
        ToolSpec(
            name="pc_delete_file",
            description="Delete a file or directory on the Windows PC. ALWAYS requires confirmation.",
            target="pc",
            safety_level=SafetyLevel.CONFIRM_REQUIRED,
            parameters_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute path of the file to delete."},
                },
                "required": ["path"],
            },
        ),
        ToolSpec(
            name="pc_send_email",
            description="Compose or send an email from the Windows PC. ALWAYS requires confirmation.",
            target="pc",
            safety_level=SafetyLevel.CONFIRM_REQUIRED,
            parameters_schema={
                "type": "object",
                "properties": {
                    "to": {"type": "string", "description": "Recipient email address."},
                    "subject": {"type": "string", "description": "Email subject."},
                    "body": {"type": "string", "description": "Email body text."},
                },
                "required": ["to", "subject", "body"],
            },
        ),
        ToolSpec(
            name="pc_shutdown_or_restart",
            description="Shut down or restart the Windows PC. ALWAYS requires confirmation.",
            target="pc",
            safety_level=SafetyLevel.CONFIRM_REQUIRED,
            parameters_schema={
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["shutdown", "restart"], "description": "Power action."},
                },
                "required": ["mode"],
            },
        ),
        # ---------------- Android Tools ----------------
        ToolSpec(
            name="open_phone_app",
            description="Open an installed app on the Android phone by name or alias (e.g., yt/youtube, whatsapp, insta/instagram, chrome, camera, maps, calculator, clock, settings, spotify).",
            target="android",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "app": {"type": "string", "description": "App name, alias, or package name."},
                },
                "required": ["app"],
            },
        ),
        ToolSpec(
            name="youtube_search",
            description="Open YouTube on the Android phone directly to search results for a topic.",
            target="android",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search topic for YouTube."},
                },
                "required": ["query"],
            },
        ),
        ToolSpec(
            name="send_whatsapp_message",
            description="Open WhatsApp chat on the Android phone with recipient and message pre-filled. ALWAYS requires confirmation.",
            target="android",
            safety_level=SafetyLevel.CONFIRM_REQUIRED,
            parameters_schema={
                "type": "object",
                "properties": {
                    "recipient": {"type": "string", "description": "Contact name or phone number."},
                    "message": {"type": "string", "description": "Message text."},
                },
                "required": ["recipient", "message"],
            },
        ),
        ToolSpec(
            name="send_sms_message",
            description="Open the Android Messages app pre-filled with recipient and SMS body. ALWAYS requires confirmation.",
            target="android",
            safety_level=SafetyLevel.CONFIRM_REQUIRED,
            parameters_schema={
                "type": "object",
                "properties": {
                    "recipient": {"type": "string", "description": "Contact name or phone number."},
                    "message": {"type": "string", "description": "SMS body text."},
                },
                "required": ["recipient", "message"],
            },
        ),
        ToolSpec(
            name="call_contact",
            description="Open the Android dialer pre-filled with the contact's number (ACTION_DIAL). ALWAYS requires confirmation.",
            target="android",
            safety_level=SafetyLevel.CONFIRM_REQUIRED,
            parameters_schema={
                "type": "object",
                "properties": {
                    "recipient": {"type": "string", "description": "Contact name or phone number."},
                },
                "required": ["recipient"],
            },
        ),
        ToolSpec(
            name="android_get_device_status",
            description="Read Android battery percentage, charging state, and foreground app.",
            target="android",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={"type": "object", "properties": {}, "required": []},
        ),
        ToolSpec(
            name="android_open_app",
            description="Launch an Android app by package name or common app alias (e.g., youtube, whatsapp, maps).",
            target="android",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "app": {"type": "string", "description": "App name or Android package ID."},
                },
                "required": ["app"],
            },
        ),
        ToolSpec(
            name="android_open_url",
            description="Open an HTTP/HTTPS URL on the Android phone using an Android Intent.",
            target="android",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "URL to open."},
                },
                "required": ["url"],
            },
        ),
        ToolSpec(
            name="android_set_alarm",
            description="Set an alarm on the Android phone via AlarmClock Intent.",
            target="android",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "hour": {"type": "integer", "description": "Hour in 24-hour format (0-23)."},
                    "minute": {"type": "integer", "description": "Minute (0-59)."},
                    "label": {"type": "string", "description": "Optional alarm label."},
                },
                "required": ["hour", "minute"],
            },
        ),
        ToolSpec(
            name="android_global_action",
            description="Perform a safe AccessibilityService global action (back, home, recents, notifications).",
            target="android",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["back", "home", "recents", "notifications"],
                        "description": "Accessibility global action name.",
                    },
                },
                "required": ["action"],
            },
        ),
        ToolSpec(
            name="android_read_screen_text",
            description="Read visible UI text from the active Android window via AccessibilityService.",
            target="android",
            safety_level=SafetyLevel.SAFE,
            parameters_schema={"type": "object", "properties": {}, "required": []},
        ),
        ToolSpec(
            name="android_tap_text",
            description="Tap a visible button or node matching exact/partial text via AccessibilityService.",
            target="android",
            safety_level=SafetyLevel.CONFIRM_REQUIRED,
            parameters_schema={
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Button or text label to tap."},
                },
                "required": ["text"],
            },
        ),
        ToolSpec(
            name="android_send_sms",
            description="Send an SMS text message from the Android phone. ALWAYS requires confirmation.",
            target="android",
            safety_level=SafetyLevel.CONFIRM_REQUIRED,
            parameters_schema={
                "type": "object",
                "properties": {
                    "phone_number": {"type": "string", "description": "Recipient phone number."},
                    "message": {"type": "string", "description": "SMS body."},
                },
                "required": ["phone_number", "message"],
            },
        ),
        ToolSpec(
            name="android_send_whatsapp",
            description="Send or draft a WhatsApp message on Android. ALWAYS requires confirmation.",
            target="android",
            safety_level=SafetyLevel.CONFIRM_REQUIRED,
            parameters_schema={
                "type": "object",
                "properties": {
                    "phone_number": {"type": "string", "description": "Recipient number with country code."},
                    "message": {"type": "string", "description": "Message text."},
                },
                "required": ["phone_number", "message"],
            },
        ),
        ToolSpec(
            name="android_place_call",
            description="Initiate a phone call on Android. ALWAYS requires confirmation.",
            target="android",
            safety_level=SafetyLevel.CONFIRM_REQUIRED,
            parameters_schema={
                "type": "object",
                "properties": {
                    "phone_number": {"type": "string", "description": "Phone number to call."},
                },
                "required": ["phone_number"],
            },
        ),
        ToolSpec(
            name="android_upi_payment",
            description="Launch a UPI payment intent on Android. ALWAYS requires confirmation.",
            target="android",
            safety_level=SafetyLevel.CONFIRM_REQUIRED,
            parameters_schema={
                "type": "object",
                "properties": {
                    "upi_id": {"type": "string", "description": "Payee UPI VPA."},
                    "amount": {"type": "number", "description": "Payment amount in INR."},
                    "note": {"type": "string", "description": "Payment note."},
                },
                "required": ["upi_id", "amount"],
            },
        ),
    ]
    return {spec.name: spec for spec in specs}


def create_default_safety_gate() -> SafetyGate:
    """Create a SafetyGate pre-populated with all canonical JARVIS tools."""
    return SafetyGate(build_default_tool_specs())


def to_gemini_function_declarations(specs: dict[str, ToolSpec]) -> list[dict[str, Any]]:
    """Convert ToolSpecs into JSON-schema function declarations for google-genai."""
    declarations: list[dict[str, Any]] = []
    for spec in specs.values():
        declarations.append(
            {
                "name": spec.name,
                "description": f"[{spec.target.upper()} | {spec.safety_level.value}] {spec.description}",
                "parameters": spec.parameters_schema,
            }
        )
    return declarations
