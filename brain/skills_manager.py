"""Milestone 27: Self-learning 'Skills Library' with Markdown YAML frontmatter and strict approval gating."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from shared.safety import ToolTier

logger = logging.getLogger(__name__)

# Raw shell tools are NEVER allowed inside auto-reusable skill recipes.
BLOCKED_SKILL_TOOLS: frozenset[str] = frozenset({"run_powershell", "pc_run_powershell"})


def _slugify_name(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", (name or "").strip().lower()).strip("_")
    if not slug:
        raise ValueError("Skill name must contain letters or digits.")
    return slug[:64]


def _parse_simple_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Parse lightweight YAML frontmatter delimited by '---' lines (zero external deps)."""
    if not text.startswith("---"):
        return {}, text.strip()
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text.strip()

    raw_meta = parts[1].strip()
    body = parts[2].strip()
    meta: dict[str, Any] = {}
    current_list_key: str | None = None

    for line in raw_meta.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list_key is not None:
            meta.setdefault(current_list_key, []).append(stripped[2:].strip().strip('"').strip("'"))
            continue
        if ":" not in stripped:
            continue
        key, val = stripped.split(":", 1)
        key = key.strip()
        val = val.strip()
        if val == "":
            meta[key] = []
            current_list_key = key
        elif val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            meta[key] = (
                [item.strip().strip('"').strip("'") for item in inner.split(",") if item.strip()]
                if inner
                else []
            )
            current_list_key = None
        elif val.lower() in {"true", "false"}:
            meta[key] = val.lower() == "true"
            current_list_key = None
        else:
            meta[key] = val.strip('"').strip("'")
            current_list_key = None

    return meta, body


def _render_frontmatter(meta: dict[str, Any], body: str) -> str:
    lines: list[str] = ["---"]
    lines.append(f"name: {meta['name']}")
    lines.append(f"description: {meta.get('description', '')}")
    triggers = meta.get("trigger_phrases") or []
    lines.append("trigger_phrases: [" + ", ".join(str(t) for t in triggers) + "]")
    tools = meta.get("allowed_tools") or []
    lines.append("allowed_tools: [" + ", ".join(str(t) for t in tools) + "]")
    lines.append(f"scope: {meta.get('scope', 'personal')}")
    lines.append(f"approved: {'true' if meta.get('approved') else 'false'}")
    lines.append("---")
    lines.append("")
    lines.append((body or "").strip())
    lines.append("")
    return "\n".join(lines)


@dataclass
class SkillRecord:
    name: str
    slug: str
    description: str
    trigger_phrases: list[str] = field(default_factory=list)
    allowed_tools: list[str] = field(default_factory=list)
    scope: str = "personal"
    approved: bool = False
    body_markdown: str = ""
    file_path: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "slug": self.slug,
            "description": self.description,
            "trigger_phrases": list(self.trigger_phrases),
            "allowed_tools": list(self.allowed_tools),
            "scope": self.scope,
            "approved": self.approved,
            "steps_markdown": self.body_markdown,
            "file_path": str(self.file_path) if self.file_path else "",
        }


class SkillsManager:
    """Loads approved Markdown skills, validates tool safety, and injects matching recipes into prompts."""

    def __init__(
        self,
        skills_dir: str | Path = "skills",
        *,
        registered_tools: Iterable[str] | None = None,
        tool_tiers: dict[str, ToolTier] | None = None,
    ) -> None:
        self.skills_dir = Path(skills_dir)
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        self._registered_tools: set[str] | None = set(registered_tools) if registered_tools is not None else None
        self._tool_tiers: dict[str, ToolTier] = dict(tool_tiers or {})
        self.all_skills: dict[str, SkillRecord] = {}
        self.active_index: dict[str, SkillRecord] = {}
        self.reload()

    def _validate_tools(self, tools: list[str]) -> None:
        for tool in tools:
            cleaned = tool.strip()
            if not cleaned:
                continue
            if cleaned in BLOCKED_SKILL_TOOLS:
                raise ValueError(
                    f"Skill cannot reference blocked raw shell tool '{cleaned}'. "
                    "Use safe structured tools instead."
                )
            if self._registered_tools is not None and cleaned not in self._registered_tools:
                raise ValueError(
                    f"Skill references unregistered tool '{cleaned}'. "
                    "Skills can ONLY reference existing registered tools."
                )

    def _safe_skill_path(self, name_or_slug: str) -> Path:
        slug = _slugify_name(name_or_slug)
        base = self.skills_dir.resolve()
        candidate = (base / f"{slug}.md").resolve()
        if candidate.parent != base:
            raise ValueError(f"Invalid skill path for '{name_or_slug}'.")
        return candidate

    def reload(self) -> None:
        """Reload skills/ folder, indexing ONLY approved=true & valid skills into active_index."""
        self.all_skills.clear()
        self.active_index.clear()

        for fp in sorted(self.skills_dir.glob("*.md")):
            try:
                raw = fp.read_text(encoding="utf-8")
                meta, body = _parse_simple_frontmatter(raw)
                name = str(meta.get("name") or fp.stem).strip()
                slug = _slugify_name(fp.stem)
                scope = str(meta.get("scope") or "personal").strip().lower()
                if scope not in {"personal", "team"}:
                    scope = "personal"
                triggers = [str(t).strip() for t in (meta.get("trigger_phrases") or []) if str(t).strip()]
                allowed_tools = [str(t).strip() for t in (meta.get("allowed_tools") or []) if str(t).strip()]
                approved = bool(meta.get("approved", False))

                # Validate tools before activating any approved skill
                self._validate_tools(allowed_tools)

                rec = SkillRecord(
                    name=name,
                    slug=slug,
                    description=str(meta.get("description") or "").strip(),
                    trigger_phrases=triggers,
                    allowed_tools=allowed_tools,
                    scope=scope,
                    approved=approved,
                    body_markdown=body,
                    file_path=fp,
                )
                self.all_skills[slug] = rec
                if rec.approved:
                    self.active_index[slug] = rec
            except Exception as exc:  # noqa: BLE001
                logger.warning("Skipping invalid skill file %s: %s", fp.name, exc)

    def draft_new_skill(
        self,
        name: str,
        description: str,
        steps_markdown: str,
        *,
        scope: str = "personal",
        trigger_phrases: list[str] | None = None,
        allowed_tools: list[str] | None = None,
    ) -> dict[str, Any]:
        """Draft a new skill file with approved=false (validates allowed_tools strictly)."""
        clean_scope = (scope or "personal").strip().lower()
        if clean_scope not in {"personal", "team"}:
            raise ValueError("Skill scope must be 'personal' or 'team'.")

        clean_tools = [str(t).strip() for t in (allowed_tools or []) if str(t).strip()]
        self._validate_tools(clean_tools)

        clean_triggers = [str(t).strip() for t in (trigger_phrases or [name]) if str(t).strip()]
        slug = _slugify_name(name)
        path = self._safe_skill_path(slug)
        meta = {
            "name": name.strip(),
            "description": (description or "").strip(),
            "trigger_phrases": clean_triggers,
            "allowed_tools": clean_tools,
            "scope": clean_scope,
            "approved": False,  # ALWAYS unapproved until explicit human approval
        }
        path.write_text(_render_frontmatter(meta, steps_markdown), encoding="utf-8")
        self.reload()
        return self.all_skills[slug].to_dict()

    def set_approved(self, name_or_slug: str, approved: bool) -> dict[str, Any]:
        """Approve or disable an existing skill file and refresh active_index."""
        slug = _slugify_name(name_or_slug)
        rec = self.all_skills.get(slug)
        if rec is None or rec.file_path is None or not rec.file_path.is_file():
            raise KeyError(f"Skill '{name_or_slug}' not found.")
        if approved:
            self._validate_tools(rec.allowed_tools)
        meta = {
            "name": rec.name,
            "description": rec.description,
            "trigger_phrases": rec.trigger_phrases,
            "allowed_tools": rec.allowed_tools,
            "scope": rec.scope,
            "approved": bool(approved),
        }
        rec.file_path.write_text(_render_frontmatter(meta, rec.body_markdown), encoding="utf-8")
        self.reload()
        return self.all_skills[slug].to_dict()

    def delete_skill(self, name_or_slug: str) -> bool:
        """Delete a skill file from skills/ and refresh active_index."""
        slug = _slugify_name(name_or_slug)
        path = self._safe_skill_path(slug)
        if not path.is_file():
            return False
        path.unlink()
        self.reload()
        return True

    def list_skills(self, *, scope: str = "team", include_unapproved: bool = False) -> list[dict[str, Any]]:
        """List accessible skills. Team scope strictly hides personal skills."""
        source = self.all_skills.values() if include_unapproved else self.active_index.values()
        clean_scope = (scope or "team").strip().lower()
        out: list[dict[str, Any]] = []
        for rec in sorted(source, key=lambda r: r.slug):
            if clean_scope == "team" and rec.scope != "team":
                continue
            out.append(rec.to_dict())
        return out

    def match_skills(self, user_text: str, *, speaker_role: str = "host") -> list[SkillRecord]:
        """Match approved skills relevant to user_text (never leaks personal skills to teammates)."""
        query = (user_text or "").strip().lower()
        if not query:
            return []
        matched: list[SkillRecord] = []
        for rec in self.active_index.values():
            if speaker_role != "host" and rec.scope != "team":
                continue
            candidates = [rec.name.lower(), rec.slug.replace("_", " ")] + [t.lower() for t in rec.trigger_phrases]
            if any(c and c in query for c in candidates):
                matched.append(rec)
        return matched

    def format_prompt_injection(self, user_text: str, *, speaker_role: str = "host") -> str:
        """Build prompt block for matching approved skills, explicitly preserving CONFIRM_REQUIRED gates."""
        matches = self.match_skills(user_text, speaker_role=speaker_role)
        if not matches:
            return ""

        blocks: list[str] = [
            "Approved Skill Recipes (NEVER bypass CONFIRM_REQUIRED gates or run unapproved tools):"
        ]
        for rec in matches:
            tool_notes: list[str] = []
            for t in rec.allowed_tools:
                tier = self._tool_tiers.get(t, ToolTier.CONFIRM_REQUIRED)
                if tier == ToolTier.CONFIRM_REQUIRED:
                    tool_notes.append(f"{t} [CONFIRM_REQUIRED — always ask user first]")
                else:
                    tool_notes.append(f"{t} [SAFE]")
            tools_str = ", ".join(tool_notes) if tool_notes else "none"
            blocks.append(
                f"Skill: {rec.name} (scope={rec.scope})\n"
                f"Allowed tools: {tools_str}\n"
                f"Steps:\n{rec.body_markdown}"
            )
        return "\n\n".join(blocks)
