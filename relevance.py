"""India-market relevance filter for news alerts.

Sits on top of the raw transcript chunks / keyword alerts and decides whether
a chunk is actually MATERIAL to the Indian market. Produces a structured
verdict your agent can act on:

    {
      "is_market_relevant": true,
      "confidence": 0.82,
      "entities": ["Trump", "tariff"],
      "sectors": ["IT", "Pharma"],
      "sentiment": "negative",
      "india_link": "tariff on Indian IT exports",
      "rationale": "Explicit tariff threat on Indian exports."
    }

ENGINE (pluggable):
  * RuleEngine   — fast, offline, no API. Default.
  * LLMEngine    — optional, calls an LLM when OPENAI_API_KEY (or a local
                   endpoint) is set, for nuanced judgement.

Only `is_market_relevant == true` alerts should reach the agent.
"""
import json
import os
import re
import threading

# ---- India-market signal lexicons -------------------------------------------

# Terms that, on their own, strongly imply India-material news.
INDIA_STRONG = [
    "india", "indian", "rbi", "reserve bank", "modi", "gst council",
    "sensex", "nifty", "bank nifty", "nse", "bse", "sebi", "rupee",
    "inr", "rbi policy", "union budget", "finance ministry",
]

# Global macro terms that are ONLY relevant if an India link is also present.
GLOBAL_MACRO = [
    "fed", "fomc", "powell", "ecb", "boe", "dollar index", "dxy",
    "oil", "brent", "crude", "gold",
]

# Sectors mapped from keywords.
SECTOR_MAP = {
    "IT": ["it sector", "infosys", "tcs", "wipro", "hcl", "tech mahindra",
            "software exports", "it exports"],
    "Pharma": ["pharma", "drug", "fda", "vaccine", "generic"],
    "Banking": ["bank", "psu bank", "private bank", "nbfc", "loan", "credit"],
    "Auto": ["auto", "ev", "cars", "two-wheeler", "oem"],
    "Energy": ["crude", "oil", "brent", "refinery", "gas", "coal", "power"],
    "Metals": ["steel", "aluminium", "copper", "iron ore"],
    "FMCG": ["fmcg", "consumer", "rural demand"],
    "Realty": ["real estate", "property", "housing"],
}

# Geopolitical / tariff triggers (the Trump / war / tariff class you care about).
GEOPOLITICAL = [
    "tariff", "tariffs", "trade war", "sanction", "sanctions", "embargo",
    "war", "invasion", "strike", "missile", "border", "ceasefire",
    "trump", "biden", "white house", "us administration",
]

SENTIMENT_POS = ["rally", "gain", "surge", "boost", "upside", "record high",
                   "upgrade", "outperform", "relief", "ease", "cut", "stimulus"]
SENTIMENT_NEG = ["fall", "crash", "slump", "plunge", "downgrade", "risk",
                   "recession", "slowdown", "fear", "sell-off", "hike", "warning"]


def _find(text, terms):
    found = []
    low = text.lower()
    for t in terms:
        if t in low:
            found.append(t)
    return found


class RuleEngine:
    """Offline rule scorer. Good enough to drop the obvious noise
    ('Trump tariffs on EU' with no India link) while keeping
    ('Trump tariffs on Indian pharma')."""

    name = "rule"

    def score(self, text, raw_keywords=None):
        if not text or not text.strip():
            return self._verdict(False, 0.0, [], [], "neutral", "", "empty chunk")

        india = _find(text, INDIA_STRONG)
        macro = _find(text, GLOBAL_MACRO)
        geo = _find(text, GEOPOLITICAL)
        sectors = []
        for sec, kws in SECTOR_MAP.items():
            if _find(text, kws):
                sectors.append(sec)

        # Entity extraction (cheap): capitalised phrases + known terms.
        entities = []
        entities += [w for w in re.findall(r"\b[A-Z][a-z]+(?:\s[A-Z][a-z]+)*\b", text) if len(w) > 2]
        entities = list(dict.fromkeys(entities))[:8]
        entities += [k for k in (raw_keywords or []) if k.lower() in text.lower()]

        pos = _find(text, SENTIMENT_POS)
        neg = _find(text, SENTIMENT_NEG)
        if neg and not pos:
            sentiment = "negative"
        elif pos and not neg:
            sentiment = "positive"
        elif pos and neg:
            sentiment = "mixed"
        else:
            sentiment = "neutral"

        # ---- relevance decision -------------------------------------------
        has_india = bool(india)
        has_geo = bool(geo)
        # Material if it explicitly references India/Indian macos,
        # OR a geopolitical/tariff event that names India or an Indian sector.
        material = has_india or (has_geo and india)

        confidence = 0.0
        rationale = ""
        if has_india:
            confidence = 0.9
            rationale = "Explicit India/Indian market reference."
        elif has_geo and india:
            confidence = 0.8
            rationale = f"Geopolitical/tariff event naming India/sectors {sectors or india}."
        elif has_geo and (sectors or macro) and not india:
            # global/geopolitical event with no India link -> noise
            confidence = 0.2
            rationale = "Global/geopolitical event with no India link."
            material = False
        elif sectors and macro:
            confidence = 0.6
            rationale = f"Sector/macro move in {sectors}."
        else:
            confidence = 0.1
            rationale = "No India-market signal detected."

        return self._verdict(material, confidence, entities, sectors, sentiment, india, rationale)

    def _verdict(self, relevant, conf, entities, sectors, sentiment, india, rationale):
        return {
            "is_market_relevant": bool(relevant),
            "confidence": round(float(conf), 2),
            "entities": entities,
            "sectors": sectors,
            "sentiment": sentiment,
            "india_link": india[0] if isinstance(india, list) and india else (india or ""),
            "rationale": rationale,
        }


class LLMEngine:
    """Optional LLM judge. Uses OPENAI_API_KEY if present; otherwise
    raises so the caller can fall back to RuleEngine."""

    name = "llm"

    def __init__(self, model="gpt-4o-mini", base_url=None):
        from openai import OpenAI
        self.client = OpenAI(
            api_key=os.environ["OPENAI_API_KEY"],
            base_url=base_url or os.environ.get("OPENAI_BASE_URL"),
        )
        self.model = model

    _SYSTEM = (
        "You are a strict India-equity-market news editor. Given a transcript "
        "chunk, decide if it is MATERIAL to Indian markets (Nifty/BankNifty/INR/"
        "sectors). Respond ONLY with JSON: "
        '{"is_market_relevant": bool, "confidence": 0-1, "entities": [str], '
        '"sectors": [str], "sentiment": "positive|negative|neutral|mixed", '
        '"india_link": str, "rationale": str}.'
    )

    def score(self, text, raw_keywords=None):
        resp = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": self._SYSTEM},
                {"role": "user", "content": text[:4000]},
            ],
            response_format={"type": "json_object"},
            temperature=0,
        )
        return json.loads(resp.choices[0].message.content)


def build_engine():
    """Return the best available engine: LLM if configured, else rules."""
    if os.environ.get("OPENAI_API_KEY"):
        try:
            return LLMEngine()
        except Exception as e:  # noqa: BLE001
            print(f"[relevance] LLM unavailable ({e}); using rules.", file=__import__("sys").stderr)
    return RuleEngine()


class RelevanceFilter:
    """Thread-safe wrapper used by the monitor."""

    def __init__(self):
        self.engine = build_engine()
        self.lock = threading.Lock()

    def judge(self, text, raw_keywords=None):
        with self.lock:
            return self.engine.score(text, raw_keywords)
