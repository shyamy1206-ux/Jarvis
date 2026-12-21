"""Unit tests for Android phone-action routing in brain/phone_actions.py and VoiceLLMAgent."""

from __future__ import annotations

import asyncio

from brain.config import Settings
from brain.llm import VoiceLLMAgent
from brain.phone_actions import parse_phone_action_intent
from brain.tools_registry import build_default_tool_specs


def test_parse_open_yt_routes_to_android_no_confirm() -> None:
    parsed = parse_phone_action_intent("open yt", source_device="android")
    assert parsed is not None
    assert parsed["tool_name"] == "open_phone_app"
    assert parsed["requires_confirmation"] is False
    assert parsed["payload"] == {
        "device": "android",
        "action": "open_phone_app",
        "app": "youtube",
    }


def test_parse_open_whatsapp_routes_to_android_no_confirm() -> None:
    parsed = parse_phone_action_intent("open whatsapp", source_device="android")
    assert parsed is not None
    assert parsed["tool_name"] == "open_phone_app"
    assert parsed["requires_confirmation"] is False
    assert parsed["payload"] == {
        "device": "android",
        "action": "open_phone_app",
        "app": "whatsapp",
    }


def test_parse_youtube_search_routes_to_android_no_confirm() -> None:
    parsed = parse_phone_action_intent("search Python on YouTube", source_device="android")
    assert parsed is not None
    assert parsed["tool_name"] == "youtube_search"
    assert parsed["requires_confirmation"] is False
    assert parsed["payload"] == {
        "device": "android",
        "action": "youtube_search",
        "query": "Python",
    }


def test_parse_whatsapp_message_requires_confirmation() -> None:
    parsed = parse_phone_action_intent("message Rahul hello on WhatsApp", source_device="android")
    assert parsed is not None
    assert parsed["tool_name"] == "send_whatsapp_message"
    assert parsed["requires_confirmation"] is True
    assert parsed["payload"] == {
        "device": "android",
        "action": "send_whatsapp_message",
        "recipient": "Rahul",
        "message": "hello",
    }


def test_parse_sms_and_call_require_confirmation() -> None:
    sms = parse_phone_action_intent("send sms to Priya running late", source_device="android")
    assert sms is not None
    assert sms["tool_name"] == "send_sms_message"
    assert sms["requires_confirmation"] is True
    assert sms["payload"]["device"] == "android"
    assert sms["payload"]["recipient"] == "Priya"
    assert sms["payload"]["message"] == "running late"

    call = parse_phone_action_intent("call Mom", source_device="android")
    assert call is not None
    assert call["tool_name"] == "call_contact"
    assert call["requires_confirmation"] is True
    assert call["payload"] == {
        "device": "android",
        "action": "call_contact",
        "recipient": "Mom",
    }


def test_explicit_laptop_requests_never_route_to_android() -> None:
    assert parse_phone_action_intent("open notepad on my laptop", source_device="android") is None
    assert parse_phone_action_intent("open youtube on my laptop", source_device="android") is None
    assert parse_phone_action_intent("open chrome on my pc", source_device="android") is None
    assert parse_phone_action_intent("open notepad", source_device="pc") is None


def test_tools_registry_includes_phone_action_specs() -> None:
    specs = build_default_tool_specs()
    for name in (
        "open_phone_app",
        "youtube_search",
        "send_whatsapp_message",
        "send_sms_message",
        "call_contact",
    ):
        assert name in specs
        assert specs[name].target == "android"


def test_voice_agent_direct_and_confirmed_phone_actions() -> None:
    agent = VoiceLLMAgent(settings=Settings(gemini_api_key=""))

    # Direct execution: open yt
    res_yt = asyncio.run(agent.generate_reply("open yt", session_id="phone-test", source_device="android"))
    assert res_yt.confirmation_required is False
    assert res_yt.client_actions == [
        {"device": "android", "action": "open_phone_app", "app": "youtube"}
    ]
    assert "YouTube" in res_yt.assistant_text

    # Direct execution: search Python on YouTube
    res_search = asyncio.run(
        agent.generate_reply("search Python on YouTube", session_id="phone-test", source_device="android")
    )
    assert res_search.confirmation_required is False
    assert res_search.client_actions == [
        {"device": "android", "action": "youtube_search", "query": "Python"}
    ]

    # Confirmation required: message Rahul hello on WhatsApp
    res_wa = asyncio.run(
        agent.generate_reply("message Rahul hello on WhatsApp", session_id="phone-test", source_device="android")
    )
    assert res_wa.confirmation_required is True
    assert res_wa.pending_confirmation is not None
    assert res_wa.pending_confirmation["target"] == "android"
    assert res_wa.client_actions == []

    # Saying "yes" executes the pending confirmation and returns the WhatsApp client_action payload
    res_yes = asyncio.run(agent.generate_reply("yes", session_id="phone-test", source_device="android"))
    assert res_yes.confirmation_required is False
    assert res_yes.client_actions == [
        {
            "device": "android",
            "action": "send_whatsapp_message",
            "recipient": "Rahul",
            "message": "hello",
        }
    ]
    assert "WhatsApp" in res_yes.assistant_text
