"""
Bilingual language detector — English vs Hindi vs Odia (including transliterated/romanized Hindi and Odia).

Detection pipeline (ordered by confidence):
  1. Explicit switch request phrases
  2. Native script Unicode characters (Devanagari/Odia) → definitely Hindi/Odia
  3. Strong language-only words (1 match sufficient)
  4. Weak language hint words (2+ matches)
  5. langdetect fallback (Bayesian classifier)
"""
from __future__ import annotations

import re
import logging
from typing import Optional

logger = logging.getLogger("language_detector")

# ── Unicode blocks ──────────────────────────────────────────────────────────
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_ODIA = re.compile(r"[\u0B00-\u0B7F]")

# ── Explicit switch requests ──────────────────────────────────────────────────
_SWITCH_TO_HINDI = re.compile(
    r"\b(hindi|हिंदी|हिन्दी|hindi\s*mein|hindi\s*me\b|hindi\s*boliye|hindi\s*baat|"
    r"hindi\s*main|speak\s*hindi|switch\s*to\s*hindi|hindi\s*please|"
    r"hindi\s*kar|hindi\s*mein\s*baat|ab\s*hindi|hindi\s*bol|"
    r"mujhe\s*hindi|hindi\s*chahiye)\b",
    re.IGNORECASE,
)
_SWITCH_TO_ENGLISH = re.compile(
    r"\b(english|english\s*mein|english\s*me\b|speak\s*english|switch\s*to\s*english|"
    r"english\s*please|english\s*boliye|english\s*baat|"
    r"let'?s?\s*speak\s*english|english\s*main|ab\s*english)\b",
    re.IGNORECASE,
)
_SWITCH_TO_ODIA = re.compile(
    r"\b(odia|ଓଡ଼ିଆ|uria|oriya|oria|udiare|odiare|odia\s*rein|odia\s*re\b|odia\s*boliye|odia\s*baat|odia\s*kuhantu|"
    r"speak\s*odia|switch\s*to\s*odia|odia\s*please|odia\s*kar|"
    r"odia\s*re\s*katha|ab\s*odia|odia\s*bol|mujhe\s*odia|odia\s*chahiye|"
    r"odia\s*katha\s*huba)\b"
    r"|(उड़िया|ओड़िया|उड़ियारे|ओड़ियारे|उडिया|ओडिया|ଓଡ଼ିଆରେ)",
    re.IGNORECASE,
)

# ── Strong Hindi-only words (1 match → Hindi) ─────────────────────────────────
# These words virtually never appear in natural English sentences.
_STRONG_HINDI = re.compile(
    r"\b("
    # Common spoken Hindi words
    r"haan|nahi|nahin|theek|achha|acha|accha|shukriya|dhanyavaad|dhanyawad|"
    r"namaste|namaskar|sahib|bhai\s*sahab|yaar|dost|"
    # Questions
    r"kya\s+hai|kaise\s+ho|kya\s+haal|kaisa\s+hai|kahan\s+hai|"
    r"kyun\s+nahi|kab\s+tak|kitna\s+time|"
    # Common phrases
    r"thoda\s+sa|bahut\s+accha|bilkul\s+sahi|koi\s+baat\s+nahi|"
    r"theek\s+hai|sab\s+theek|aap\s+kaise|main\s+samajh|"
    r"mujhe\s+batao|please\s+batao|kya\s+aap|aap\s+bata|"
    r"ek\s+minute|ek\s+second|zaroor|bilkul|jawab\s+do|"
    # Verbs (common in speech)
    r"chahiye|chahta|chahti|milega|milegi|karunga|karenge|"
    r"samjha|samjhi|suniye|dekho|dekhi|jaiye|"
    # Identity / pronouns in Hindi context
    r"main\s+hoon|aap\s+hain|woh\s+hai|hum\s+hain|"
    r"mera\s+naam|aapka\s+naam|unka\s+naam|"
    # Hindi connectors / particles
    r"lekin\s|magar\s|isliye\s|isiliye\s|kyonki\s|"
    r"phir\s+bhi|ab\s+tak|abhi\s+tak|fir\s+se|dobara"
    r")\b",
    re.IGNORECASE,
)

# ── Strong Odia-only words (1 match → Odia) ─────────────────────────────────
_STRONG_ODIA = re.compile(
    r"\b("
    r"kemiti|namaskar|dhanyabaad|dhanyabad|hawn|nahin|mote|apana|apanka|dayakari|"
    r"kana\s+chalichi|kana\s+hela|kana\s+habo|kemiti\s+achhanti|kebe\s+habo|"
    r"kana\s+pachari|mu\s+bujhili|dayakari\s+kuhantu|kana\s+chahunchhanti|"
    r"chahunchhi|chahunchhanti|karibe|kuhantu|khojuchhi|maguchi|"
    r"amara\s+team|kete\s+loka|kete\s+time|kete\s+baje|apekhya\s+karantu|"
    r"bhala\s+achhi|bhala\s+achhanti|uria|oriya|oria|udiare|odiare"
    r")\b"
    r"|(उड़िया|ओड़िया|उड़ियारे|ओड़ियारे|उडिया|ओडिया|ଓଡ଼ିଆରେ)",
    re.IGNORECASE,
)

# ── Weak Hindi hint words (2+ matches → Hindi) ───────────────────────────────
_WEAK_HINDI = re.compile(
    r"\b("
    r"kya|aap|main|mein|hai|hain|hoon|nahi|haan|kaise|kyun|kab|kahan|"
    r"achha|theek|shukriya|bhai|ji\b|matlab|samajh|jaanna|chahta|"
    r"batao|bataye|mujhe|hamare|aapka|kaisa|iska|uska|yahan|wahan|zaroor|"
    r"bahut|bohot|thoda|zyada|kam|accha|bilkul|bas|toh|na\b|"
    r"hoga|hogi|karega|karegi|bolna|sunna|dekhna|jaana|aana|"
    r"unka|unki|unhe|humara|tumhara|tera|meri|teri|uski|uska|"
    r"phir|fir|lekin|magar|aur\b|ya\b|agar|jab|tab|woh|yeh|"
    r"abhi|kabhi|sab|kuch|kitna|kitni|kaafi|zyaada|"
    r"pehle|baad|saath|bina|liye|wala|wala|wali|waale|"
    r"gaya|gayi|gaye|raha|rahi|rahe|tha|thi|the|"
    r"padh|likh|bol|sun|dekh|ja|aa|kar|le|de|"
    r"karo|karna|karta|karti|karein|kariye|"
    r"samjha|samjhe|bata|batao|suno|dekho|"
    r"dono|teeno|sab\s+log|har\s+koi|koi\s+bhi|"
    r"kal|aaj|parso|subah|shaam|raat|din|mahina|saal|"
    r"ghar|daftar|office\s+mein|kaam|paisa|rupaye|"
    r"acchi|buri|bada|chota|lamba|chhota|naya|purana"
    r")\b",
    re.IGNORECASE,
)
_WEAK_THRESHOLD = 2

# ── Weak Odia hint words (2+ matches → Odia) ───────────────────────────────
_WEAK_ODIA = re.compile(
    r"\b("
    r"kana|kemiti|apana|mu|re\b|achi|achanti|nahin|hawn|ki\b|kaheinki|kebe|kaunasi|"
    r"bhala|thik|dhanyabaad|bhai|ji\b|matlab|bujhibaku|chahunchhi|chahunchhanti|"
    r"kuhantu|mote|amara|apanka|kete|bhali|ete|sehi|ethire|sethire|zaroor|"
    r"bahut|bohot|thore|adhika|kama|bhala|purubaru|bas|tebe|na\b|"
    r"haba|habo|kariba|karibe|kahiba|suniba|dekhiba|jiba|asiba|"
    r"tanka|tankara|amara|apanankara|tora|mora|torara|sehi|ehi|"
    r"pare|arambha|sahita|bina|pain|bala|bali|bale|"
    r"gala|gale|rahi|rahila|rahile|thila|thili|thile|"
    r"padh|likh|kaho|suno|dekho|ja|asa|kara|nia|dia|"
    r"karantu|kariba|kare|karantu|karile|"
    r"bujhili|bujhila|katha|suno|dekho|"
    r"duhi|tini|sabu\s+loka|sabhiye|kehi\s+bhi|"
    r"kali|aji|paradina|sakala|sandhya|rati|dina|masa|barsa|"
    r"ghara|office|office\s+re|kama|paisa|taka"
    r")\b",
    re.IGNORECASE,
)


class LanguageDetector:
    """Detects Hindi vs Odia vs English from transcribed speech text."""

    def __init__(self):
        self._langdetect_ok = False
        try:
            import langdetect  # noqa: F401
            self._langdetect_ok = True
        except ImportError:
            logger.warning("langdetect not available; using heuristics only")

    def detect(self, text: str, current_lang: str = "en") -> str:
        """Return 'hi', 'or', or 'en'."""
        if not text or not text.strip():
            return current_lang

        # 1. Explicit switch requests (always overrides)
        if _SWITCH_TO_ODIA.search(text):
            return "or"
        if _SWITCH_TO_HINDI.search(text):
            return "hi"
        if _SWITCH_TO_ENGLISH.search(text):
            return "en"

        # 2. Native script checks (bypassed if already in the other Indian language)
        if current_lang != "hi":
            if _ODIA.search(text):
                return "or"
        if current_lang != "or":
            if _DEVANAGARI.search(text):
                return "hi"

        # 3. Sticky State: Odia
        if current_lang == "or":
            hits_odia = len(_WEAK_ODIA.findall(text))
            if _STRONG_ODIA.search(text) or hits_odia > 0:
                return "or"
            if self._langdetect_ok:
                try:
                    import langdetect
                    lang = langdetect.detect(text)
                    if lang == "en":
                        return "en"
                except Exception:
                    pass
            return "or"

        # 4. Sticky State: Hindi
        if current_lang == "hi":
            hits_hindi = len(_WEAK_HINDI.findall(text))
            # One weak word ("me", "to"...) also occurs in plain English; for longer
            # sentences require two before staying in Hindi.
            needed = 2 if len(text.split()) >= 5 else 1
            if _STRONG_HINDI.search(text) or hits_hindi >= needed:
                return "hi"
            # Latin-script sentence with no Hindi words at all → English. (langdetect
            # often labels short English as fr/so/af, which would otherwise keep Hindi.)
            if hits_hindi == 0 and len(text.split()) >= 3 and text.isascii():
                return "en"
            if self._langdetect_ok:
                try:
                    import langdetect
                    lang = langdetect.detect(text)
                    if lang == "en":
                        return "en"
                except Exception:
                    pass
            return "hi"

        # 5. Default state (English starting point):
        if _STRONG_ODIA.search(text):
            return "or"
        if _STRONG_HINDI.search(text):
            return "hi"

        hits_odia = len(_WEAK_ODIA.findall(text))
        hits_hindi = len(_WEAK_HINDI.findall(text))

        if hits_odia >= _WEAK_THRESHOLD and hits_odia > hits_hindi:
            return "or"
        if hits_hindi >= _WEAK_THRESHOLD:
            return "hi"

        if self._langdetect_ok:
            try:
                import langdetect
                lang = langdetect.detect(text)
                if lang == "or":
                    return "or"
                if lang in ("hi", "mr", "ne", "gu", "pa", "ur"):
                    return "hi"
            except Exception:
                pass

        return "en"

    def is_switch_request(self, text: str) -> Optional[str]:
        """Return 'hi', 'or', 'en', or None."""
        if _SWITCH_TO_ODIA.search(text):
            return "or"
        if _SWITCH_TO_HINDI.search(text):
            return "hi"
        if _SWITCH_TO_ENGLISH.search(text):
            return "en"
        return None
