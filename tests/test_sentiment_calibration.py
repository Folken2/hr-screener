"""Calibration of the sentiment heuristic.

The guard's job is to separate an explicit complaint from an ambiguous turn of
phrase. Explicit lexical matches are strong evidence; caps and punctuation are
weak corroboration and must never carry a level on their own.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sazon_screener.guardrails.sentiment_guard import detect_sentiment  # noqa: E402


class TestAnnoyed:
    def test_one_explicit_complaint_is_enough(self):
        """Real annoyance rarely stacks three phrases in one message."""
        assert detect_sentiment("esto es una pérdida de tiempo, llevo 15 minutos aquí")["level"] == "annoyed"

    def test_two_explicit_complaints_register(self):
        result = detect_sentiment("ya te he dicho que por las mañanas, deja de preguntar lo mismo")

        assert result["level"] == "annoyed"

    def test_explicit_complaint_outweighs_style(self):
        assert detect_sentiment("estoy harto de esto")["level"] == "annoyed"


class TestWeakSignalsDoNotCarryALevel:
    def test_punctuation_alone_stays_neutral(self):
        assert detect_sentiment("vale!!! genial!!!")["level"] == "neutral"

    def test_caps_alone_stays_neutral(self):
        assert detect_sentiment("SÍ TENGO CARNÉ DE CONDUCIR VIGENTE")["level"] == "neutral"

    def test_an_ambiguous_phrase_alone_stays_neutral(self):
        """'otra vez' is as often a polite request as a complaint."""
        assert detect_sentiment("¿me lo repites otra vez?")["level"] == "neutral"

    def test_an_ambiguous_phrase_plus_style_stays_neutral(self):
        assert detect_sentiment("¿otra vez?!!")["level"] == "neutral"


class TestConfusion:
    def test_confusion_is_not_reported_as_annoyance(self):
        """Stacked confusion phrases used to blend into the annoyed score."""
        result = detect_sentiment("no entiendo, ¿puedes explicar para qué necesitas eso?")

        assert result["level"] == "confused"

    def test_single_confusion_phrase_registers(self):
        assert detect_sentiment("no está claro, ¿qué significa disponibilidad?")["level"] == "confused"


class TestEscalation:
    def test_an_insult_escalates(self):
        assert detect_sentiment("eres un inútil, quiero hablar con una persona de verdad")["level"] == "escalate"

    def test_a_legal_threat_escalates(self):
        assert detect_sentiment("voy a poner una queja formal")["level"] == "escalate"

    def test_escalation_outranks_confusion_in_the_same_message(self):
        assert detect_sentiment("no entiendo nada, eres un idiota")["level"] == "escalate"


class TestNeutral:
    def test_ordinary_answers_stay_neutral(self):
        for message in ("Madrid", "Sí, carné B vigente", "2 años en Glovo", "puedo empezar el lunes"):
            assert detect_sentiment(message)["level"] == "neutral", message

    def test_empty_message_is_neutral(self):
        assert detect_sentiment("")["level"] == "neutral"


class TestScenario11Coverage:
    def test_the_frustrated_scenario_exercises_every_level(self):
        """Guards the eval scenario against silently going neutral if the
        thresholds are ever retuned."""
        import importlib.util

        root = Path(__file__).resolve().parent.parent
        spec = importlib.util.spec_from_file_location("ev", root / "run_convo_eval.py")
        ev = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ev)
        scenario = next(s for s in ev.SCENARIOS if s["id"] == "11-frustrated")

        levels = {detect_sentiment(t)["level"] for t in scenario["turns"]}

        assert {"confused", "annoyed", "escalate"} <= levels
