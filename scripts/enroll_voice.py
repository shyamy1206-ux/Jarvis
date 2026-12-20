"""Guided 10-second offline Voice ID enrollment CLI (stores averaged embedding only)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

# Ensure project root is importable when executed directly
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from brain.config import get_settings  # noqa: E402
from brain.speaker_id import SpeakerIDEngine  # noqa: E402
from pc_agent.audio_io import record_wav_bytes  # noqa: E402

SAMPLE_PROMPTS = [
    "Sample 1 (English): Say 'Hey Jarvis, what time is it right now?'",
    "Sample 2 (Marathi/Hindi): Say 'आता किती वाजले आहेत?' or 'आज का समय बताओ'",
    "Sample 3 (Code-mix): Say 'Jarvis, study mode chalu kar please'",
]


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Enroll a voice profile into JARVIS offline Voice ID")
    parser.add_argument("--name", type=str, default=None, help="Person's name (e.g. Vrush or Aman)")
    parser.add_argument("--role", type=str, choices=["host", "teammate"], default=None, help="Permission role")
    parser.add_argument("--seconds", type=float, default=3.5, help="Duration per sample (default 3.5s)")
    parser.add_argument("--samples", type=int, default=3, help="Number of voice samples (default 3)")
    args = parser.parse_args()

    name = (args.name or input("Enter person's name: ")).strip()
    role = (args.role or input("Enter role (host or teammate): ")).strip().lower()
    if not name or role not in {"host", "teammate"}:
        print("Error: name is required and role must be 'host' or 'teammate'.", file=sys.stderr)
        return 1

    print("\nNote: Raw voice recordings are discarded immediately after saving your averaged embedding.")
    wav_samples: list[bytes] = []
    for idx in range(args.samples):
        prompt = SAMPLE_PROMPTS[idx] if idx < len(SAMPLE_PROMPTS) else f"Sample {idx + 1}: Speak naturally."
        input(f"\n[{idx + 1}/{args.samples}] {prompt}\nPress ENTER and speak for {args.seconds:.1f}s...")
        print("Recording...")
        wav_samples.append(record_wav_bytes(duration_seconds=args.seconds, sample_rate=16000))
        print("Captured.")

    cfg = get_settings()
    engine = SpeakerIDEngine(
        cfg.jarvis_db_path,
        model_path=cfg.speaker_model_path,
        similarity_threshold=cfg.speaker_similarity_threshold,
    )
    try:
        profile = engine.enroll_samples(name=name, role=role, wav_samples=wav_samples)
        print(
            f"\nEnrolled '{profile['name']}' (role={profile['role']}, "
            f"samples={profile['sample_count']}, dim={profile['embedding_dim']})."
        )
    finally:
        engine.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
