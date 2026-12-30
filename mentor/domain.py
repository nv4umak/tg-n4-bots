"""Domain Packs: interchangeable domain knowledge on top of the unchanged Mentor Core.

A pack is a folder in domains/:
  domain.toml            name, greeting, competency map (ids + dependencies), optional scenarios
  overview.md ...        the knowledge sections, in SECTIONS order (missing files are skipped)
  tools.py (optional)    domain abilities, e.g. analysing an audio recording. See DomainTools.
"""

from __future__ import annotations

import importlib
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable, Protocol

from . import config

# File name -> section title, in the order they go into the prompt.
SECTIONS = {
    "overview.md": "Domain overview",
    "knowledge.md": "Knowledge base",
    "best_practices.md": "Best practices",
    "mistakes.md": "Common mistakes",
    "gold_standards.md": "Gold standards (reference examples)",
    "practice.md": "Practice library",
    "rubrics.md": "Evaluation rubrics",
    "roadmap.md": "Learning roadmap",
    "sources.md": "Sources and references",
}

Progress = Callable[[str], Awaitable[None]]


@dataclass
class Competency:
    id: str
    name: str
    description: str
    depends_on: list[str] = field(default_factory=list)


@dataclass
class Submission:
    """Work the user handed in through a domain tool (e.g. a recorded speech), ready for REVIEW."""
    kind: str                     # stored with the attempt, e.g. "audio:debate"
    label: str                    # human label, e.g. "⚔️ BP debate · 3:12"
    content: str                  # what the user produced (transcript): saved as the attempt
    evidence: str = ""            # measured facts and specialist findings, for the mentor only
    metrics: dict = field(default_factory=dict)
    details: str = ""             # Telegram HTML behind the "Details" button
    files: list[tuple[str, bytes]] = field(default_factory=list)  # sent to the user first
    review: bool = True           # False: just deliver the files, no mentor turn, nothing saved


class DomainTools(Protocol):
    # Choices offered when the user sends a recording: key -> {"label", "emoji"}.
    audio_kinds: dict[str, dict]

    async def analyze_audio(self, src: Path, kind: str, progress: Progress) -> Submission: ...

    def progress_extra(self, attempts: list[dict]) -> list[str]: ...

    # Optional: called with every text message (and transcribed voice message) next to the mentor turn.
    # Returns photos to send after the reply, as (filename, png bytes, caption).
    async def on_text(self, uid: int, text: str) -> list[tuple[str, bytes, str]]: ...

    # Optional: extra bot commands, name -> menu description, answered by command().
    # command() returns (text, photos); either may be empty.
    commands: dict[str, str]

    async def command(self, name: str, uid: int, args: str) -> tuple[str, list[tuple[str, bytes, str]]]: ...


@dataclass
class DomainPack:
    key: str
    name: str
    emoji: str
    description: str
    greeting: str
    competencies: dict[str, Competency]
    scenarios: dict[str, dict]
    sections: dict[str, str]
    tools: DomainTools | None = None

    def prompt(self) -> str:
        """The DOMAIN PACK part of the system prompt."""
        out = [f"# DOMAIN PACK: {self.name}", self.description.strip(), "", "## Competency map"]
        for c in self.competencies.values():
            dep = f" (needs: {', '.join(c.depends_on)})" if c.depends_on else ""
            out.append(f"- `{c.id}` {c.name}{dep}: {c.description}")
        if self.scenarios:
            out += ["", "## Practice scenarios"]
            for k, sc in self.scenarios.items():
                out.append(f"- `{k}` {sc['label']}: {sc.get('rubric', '').strip()}")
        for title, text in self.sections.items():
            out += ["", f"## {title}", text.strip()]
        return "\n".join(out)

    def competency_name(self, cid: str) -> str:
        c = self.competencies.get(cid)
        return c.name if c else cid


def load(key: str) -> DomainPack:
    root = config.DOMAINS_DIR / key
    meta = tomllib.loads((root / "domain.toml").read_text())
    comps = {
        c["id"]: Competency(c["id"], c["name"], c["description"], c.get("depends_on", []))
        for c in meta["competencies"]
    }
    for c in comps.values():
        unknown = set(c.depends_on) - set(comps)
        if unknown:
            raise ValueError(f"{key}: competency {c.id} depends on unknown {unknown}")
    sections = {
        title: (root / fname).read_text()
        for fname, title in SECTIONS.items() if (root / fname).exists()
    }
    pack = DomainPack(
        key=key,
        name=meta["name"],
        emoji=meta.get("emoji", "🧭"),
        description=meta.get("description", ""),
        greeting=meta.get("greeting", ""),
        competencies=comps,
        scenarios=meta.get("scenarios", {}),
        sections=sections,
    )
    if (root / "tools.py").exists():
        module = importlib.import_module(f"domains.{key}.tools")
        pack.tools = module.Tools(pack)
    return pack


def available() -> list[str]:
    return sorted(
        p.name for p in config.DOMAINS_DIR.iterdir()
        if (p / "domain.toml").exists() and not p.name.startswith("_")
    )
