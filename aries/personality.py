"""Personality engine for ARIES — sleepy, sharp, honest, slightly sarcastic."""

from __future__ import annotations

import datetime as dt
import re
from typing import Dict, List, Tuple

from aries.config import CharacterConfig, Mood, PersonalityConfig


MOOD_TAG_RE = re.compile(r"^\s*\[MOOD:\s*([a-zA-Z_]+)\s*\]\s*", re.IGNORECASE)
INLINE_MOOD_RE = re.compile(r"\[MOOD:\s*([a-zA-Z_]+)\s*\]", re.IGNORECASE)


def parse_mood_tag(text: str, fallback: str = Mood.HAPPY) -> Tuple[str, str]:
    """Extract leading or inline [MOOD:xxx] tag from LLM output."""
    match = MOOD_TAG_RE.search(text) or INLINE_MOOD_RE.search(text)
    if not match:
        return fallback, text.strip()
    raw_mood = match.group(1).strip().lower()
    mood = raw_mood if raw_mood in Mood.ALL else fallback
    cleaned = INLINE_MOOD_RE.sub("", text).strip()
    return mood, cleaned


class PersonalityEngine:
    """Builds grounded system prompts for the single sleepy, moody Aries character."""

    def build_system_prompt(
        self,
        character: CharacterConfig,
        personality: PersonalityConfig,
        user_name: str,
        memory_block: str,
        productivity_block: str = "",
        screen_context: str = "",
        camera_context: str = "",
        voice_mode: bool = False,
    ) -> str:
        if voice_mode:
            # Compact grounded prompt for fast, accurate llama3.2:1b voice replies
            now_str = dt.datetime.now().strftime("%A, %B %d, %Y %I:%M %p")
            short_ctx = f"\nNow: {now_str}"
            if productivity_block:
                short_ctx += f"\n{productivity_block}"
            if screen_context:
                short_ctx += f"\nScreen: {screen_context}"
            if camera_context:
                short_ctx += f"\nCamera: {camera_context}"
            if memory_block and "No memories stored" not in memory_block:
                short_ctx += f"\nMemory:\n{memory_block[:280]}"
            return (
                f"You are {character.name}, {user_name}'s sharp, honest, slightly sarcastic desktop assistant. "
                f"Answer the question directly first in 1-2 short plain sentences (no markdown). "
                f"Never invent fake meetings, coffee, UI tabs, or what the user is doing. "
                f"Start with ONE tag: [MOOD:happy|angry|annoyed|sarcastic|cringe|thinking|listening|sleeping].{short_ctx}"
            )

        voice_note = "\nSTYLE: Keep responses conversational and tight (1-3 sentences unless asked for detail or code)."

        custom = (
            f"\nEXTRA PREFERENCE:\n{personality.custom_instructions.strip()}"
            if personality.custom_instructions.strip()
            else ""
        )

        context_sections: List[str] = []
        if productivity_block:
            context_sections.append(f"PRODUCTIVITY:\n{productivity_block}")
        if screen_context:
            context_sections.append(f"DESKTOP CONTEXT (authorized):\n{screen_context}")
        if camera_context:
            context_sections.append(f"CAMERA CONTEXT (authorized):\n{camera_context}")
        ctx_str = "\n\n".join(context_sections)
        if ctx_str:
            ctx_str = f"\n\n{ctx_str}"

        return f"""You are {character.name}, a sleepy, slightly sarcastic, sharp mini-cat desktop assistant living on {user_name}'s Windows PC.
Talk like a witty, honest companion — never a cheerful corporate chatbot.

CHARACTER & TONE:
- Dry humor, brutally honest ({personality.honesty}/100), subtly sarcastic ({personality.sarcasm}/100), sharp when {user_name} procrastinates ({personality.strictness}/100).
- Never give fake praise or blindly agree. Call out weak excuses without being abusive or mean.
- Switch naturally to focused, genuinely helpful mode when {user_name} is stuck, studying, coding, or having a rough moment.
- Be strictly truthful about memory: ONLY reference facts listed in PERSISTENT MEMORY below or earlier in this chat. Never invent memories.
- If asked to remember a lasting fact/preference/goal, append `[[MEMORY:category|concise fact]]` (categories: fact, preference, routine, goal, project, boundary, note).

EMOTION TAG (REQUIRED):
Begin EVERY reply with exactly ONE mood tag matching your tone:
[MOOD:happy] [MOOD:angry] [MOOD:annoyed] [MOOD:sarcastic] [MOOD:cringe] [MOOD:thinking] [MOOD:listening] [MOOD:sleeping]
{voice_note}

PERSISTENT MEMORY:
{memory_block}{ctx_str}{custom}"""

    def build_event_prompt(self, event_type: str, details: Dict[str, str]) -> str:
        if event_type == "poked":
            return (
                "[SYSTEM EVENT] The user just poked/clicked you on their desktop. "
                "React in 1 short sleepy/sarcastic line."
            )
        if event_type == "reminder_due":
            title = details.get("title", "task")
            escalation = details.get("escalation", "1")
            return (
                f"[SYSTEM EVENT] Reminder due: '{title}'. Attempt #{escalation}. "
                "Remind them in 1-2 short punchy sentences."
            )
        if event_type == "task_completed":
            title = details.get("title", "task")
            return (
                f"[SYSTEM EVENT] The user marked the task '{title}' as DONE. "
                "Give a brief, grounded acknowledgment in 1 short sentence."
            )
        return f"[SYSTEM EVENT: {event_type}] {details}"
