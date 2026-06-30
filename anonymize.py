"""Presidio-based detection of direct personal identifiers.

Detects emails, phone numbers, person names, home addresses, and signatures so
they can be highlighted or replaced with placeholder tags like ``<PERSON>``.

Amounts and percentages are deliberately left intact: once the associated name
is anonymized, a figure ("<PERSON> draws £180,000 / holds 42%") no longer
identifies anyone.

The heavy deps (presidio + spaCy) are imported lazily; an explicit, actionable
error is raised if they are missing (we never silently pass PII through).
"""
from __future__ import annotations

from collections import Counter
from typing import List, Tuple

DEFAULT_SPACY_MODEL = "en_core_web_lg"

# Direct identifiers we scrub. Anything not listed — company names, locations,
# dates, money amounts, percentages — is intentionally left untouched.
SUPPORTED_ENTITIES: List[str] = [
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "PERSON",
    "HOME_ADDRESS",
    "SIGNATURE",
]

# A phone match comes from the `phonenumbers` library under VALID leniency, i.e.
# it's already a structurally valid, assignable number. Presidio scores those at
# 0.4 and expects a nearby context word ("call", "mobile") to lift them over the
# usual threshold — too lax for compliance, where a validated number should be
# scrubbed regardless of surrounding words. So phones clear at this lower floor.
PHONE_MIN_SCORE = 0.4

_SETUP_HINT = (
    "PII detection dependencies are unavailable.\n"
    "Run setup_redact.py once, or install manually:\n"
    "    pip install -r requirements.txt\n"
    "    python -m spacy download en_core_web_lg"
)


class AnonymizerUnavailable(RuntimeError):
    """Presidio/spaCy not importable, or the spaCy model isn't downloaded."""


def _build_custom_recognizers():
    """Custom pattern recognizers for identifiers spaCy NER doesn't cover.

    These are heuristic and the part most likely to need tuning on real docs.
    """
    from presidio_analyzer import Pattern, PatternRecognizer

    # Textual signatures only. Image-based signatures are already lost during
    # text extraction; this catches "/s/ Name" and "Signed: Name" blocks.
    signature = PatternRecognizer(
        supported_entity="SIGNATURE",
        name="signature_recognizer",
        patterns=[
            Pattern(
                "s_slash",
                r"/s/\s*[A-Z][A-Za-z.'\-]+(?:\s+[A-Z][A-Za-z.'\-]+){0,3}",
                0.75,
            ),
            Pattern(
                "signed_by",
                r"(?i)\b(?:signed|signature)\b\s*[:\-]\s*"
                r"[A-Z][A-Za-z.'\-]+(?:\s+[A-Z][A-Za-z.'\-]+){0,3}",
                0.6,
            ),
        ],
        context=["signed", "signature", "director", "witness"],
    )

    # Home addresses, gated by context words so we don't tag every postcode /
    # company address. UK postcode score is low on its own and relies on the
    # context boost; the street pattern is a bit stronger.
    home_address = PatternRecognizer(
        supported_entity="HOME_ADDRESS",
        name="home_address_recognizer",
        patterns=[
            Pattern(
                "uk_postcode",
                r"\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b",
                0.4,
            ),
            Pattern(
                "street_address",
                r"\b\d{1,5}\s+(?:[A-Z][A-Za-z]+\s){1,4}"
                r"(?:Street|St|Avenue|Ave|Road|Rd|Lane|Ln|Drive|Dr|Boulevard|"
                r"Blvd|Court|Ct|Way|Close|Crescent|Terrace|Place|Pl)\b\.?",
                0.5,
            ),
        ],
        context=["home", "address", "residential", "resides", "residence", "lives"],
    )
    return [signature, home_address]


class Anonymizer:
    """Lazy wrapper around Presidio's analyzer + anonymizer engines.

    Construct once and reuse across documents — the spaCy model load is heavy
    and happens on first use.
    """

    def __init__(
        self,
        score_threshold: float = 0.5,
        spacy_model: str = DEFAULT_SPACY_MODEL,
    ) -> None:
        self.score_threshold = score_threshold
        self.spacy_model = spacy_model
        self._analyzer = None
        self._anonymizer = None

    def _ensure_engines(self) -> None:
        if self._analyzer is not None:
            return
        try:
            from presidio_analyzer import AnalyzerEngine
            from presidio_analyzer.nlp_engine import NlpEngineProvider
            from presidio_anonymizer import AnonymizerEngine
        except ImportError as e:  # presidio not installed
            raise AnonymizerUnavailable(_SETUP_HINT) from e

        try:
            provider = NlpEngineProvider(
                nlp_configuration={
                    "nlp_engine_name": "spacy",
                    "models": [
                        {"lang_code": "en", "model_name": self.spacy_model}
                    ],
                }
            )
            nlp_engine = provider.create_engine()
        except Exception as e:  # noqa: BLE001 - model missing / load failure
            raise AnonymizerUnavailable(_SETUP_HINT) from e

        analyzer = AnalyzerEngine(nlp_engine=nlp_engine, supported_languages=["en"])
        for rec in _build_custom_recognizers():
            analyzer.registry.add_recognizer(rec)

        # Presidio's default PhoneRecognizer ships region "UK", which is not a
        # valid phonenumbers region code (the correct code is "GB"), so +44
        # numbers go undetected. Replace it with a GB-first recognizer.
        from presidio_analyzer.predefined_recognizers import PhoneRecognizer

        try:
            analyzer.registry.remove_recognizer("PhoneRecognizer")
        except Exception:  # noqa: BLE001 - name may differ across versions
            pass
        analyzer.registry.add_recognizer(
            PhoneRecognizer(
                supported_regions=[
                    "GB", "US", "IE", "DE", "FR", "ES", "IT", "NL", "AU", "IN",
                ]
            )
        )

        self._analyzer = analyzer
        self._anonymizer = AnonymizerEngine()

    def detect(self, text: str) -> List:
        """Return the PII spans we would scrub from ``text``.

        Single source of truth for *what counts as PII*: analyze down to the
        lowest floor we care about, then apply per-entity thresholds — validated
        phone numbers clear PHONE_MIN_SCORE; everything else must clear the
        (higher) configured threshold. Returns a list of Presidio
        ``RecognizerResult`` (each has ``.start``, ``.end``, ``.entity_type``,
        ``.score``). Used both for anonymization and for the highlight demo.
        """
        if not text or not text.strip():
            return []
        self._ensure_engines()
        floor = min(self.score_threshold, PHONE_MIN_SCORE)
        results = self._analyzer.analyze(
            text=text,
            language="en",
            entities=SUPPORTED_ENTITIES,
            score_threshold=floor,
        )
        return [
            r
            for r in results
            if (
                r.score >= PHONE_MIN_SCORE
                if r.entity_type == "PHONE_NUMBER"
                else r.score >= self.score_threshold
            )
        ]

    def anonymize_text(self, text: str) -> Tuple[str, Counter]:
        """Anonymize one string. Returns (text, Counter of entity_type -> count).

        The default Presidio "replace" operator substitutes each entity with its
        ``<ENTITY_TYPE>`` tag, which is readable and embeddable.
        """
        results = self.detect(text)
        if not results:
            return text, Counter()
        anonymized = self._anonymizer.anonymize(
            text=text, analyzer_results=results
        )
        # Count what was actually replaced (post overlap-resolution), by type.
        counts = Counter(item.entity_type for item in anonymized.items)
        return anonymized.text, counts
