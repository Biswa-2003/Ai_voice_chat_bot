"""
Buddy registry — every selectable AI persona ("buddy") in the UI.

A buddy bundles: who it is (name, role, gender), which prompt/scenario it runs,
which Indian voice it speaks with (Sarvam bulbul:v3 speaker + Edge fallback
voices), its opening greeting, filler words, suggestion chips and goal tracker.

Interview buddies run mock job interviews; business buddies are the original
presale / sales / marketing assistants.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

# Edge-TTS Indian voices (fallback when Sarvam is unavailable)
_EDGE_FEMALE = {"en": "en-IN-NeerjaNeural", "hi": "hi-IN-SwaraNeural", "or": "en-IN-NeerjaNeural"}
_EDGE_MALE = {"en": "en-IN-PrabhatNeural", "hi": "hi-IN-MadhurNeural", "or": "en-IN-PrabhatNeural"}

_FILLERS = {
    "en": ["Hmm.", "I see.", "Okay.", "Right."],
    "hi": ["हम्म।", "अच्छा।", "ठीक है।", "जी।"],
    "or": ["Hmm.", "Bujhili.", "Thik achhi."],
}

# goal rules: list of (label, keywords). A goal is ticked once its keywords
# appear in a bot question that the user has answered, or in the user's own words.
GoalRules = List[Tuple[str, List[str]]]

BUDDIES: Dict[str, dict] = {
    # ── Interview buddies ────────────────────────────────────────────────
    "ananya": {
        "id": "ananya",
        "category": "interview",
        "name": "Ananya Sharma",
        "short_name": "Ananya",
        "gender": "female",
        "role": "HR Interviewer",
        "tagline": "HR & behavioural round: introductions, strengths, culture fit and salary talk.",
        "tags": ["HR round", "Freshers", "Behavioural"],
        "scenario": "hr_interview",
        "keyterms": ["notice period", "fresher", "internship", "appraisal", "per annum", "relocation"],
        "color": "#2563eb",
        "sarvam_speaker": "shreya",
        "edge": _EDGE_FEMALE,
        "greeting": {
            "en": "Hello, and welcome! I'm Ananya, and I'll be taking your HR round today. "
                  "Please relax, there are no trick questions. To start, could you tell me a little about yourself?",
            "hi": "नमस्ते और स्वागत है! मैं अनन्या हूँ, और आज आपका HR राउंड मैं लूँगी। "
                  "आराम से बात कीजिए। शुरुआत के लिए, अपने बारे में थोड़ा बताइए।",
        },
        "suggestions": [
            "I'm a fresher with a B.Tech in Computer Science",
            "My biggest strength is problem solving",
            "My expected CTC is 6 LPA",
            "Can we continue in Hindi?",
            "How did I do so far?",
        ],
        "goals": [
            ("Self introduction", ["about yourself", "introduce", "introduction", "my name", "apne baare", "अपने बारे"]),
            ("Strengths & weaknesses", ["strength", "weakness", "कमज़ोरी", "ताकत"]),
            ("Why this role", ["why this", "why do you want", "why should we", "interested in this", "why our"]),
            ("Situation example", ["a time when", "situation", "conflict", "challenge you faced", "example"]),
            ("Salary & notice period", ["salary", "ctc", "lpa", "notice period", "expectation", "सैलरी"]),
            ("Feedback & wrap-up", ["feedback", "questions for me", "any questions", "how did i do", "overall"]),
        ],
    },
    "rohan": {
        "id": "rohan",
        "category": "interview",
        "name": "Rohan Verma",
        "short_name": "Rohan",
        "gender": "male",
        "role": "Technical Interviewer",
        "tagline": "Software engineering round: projects, CS fundamentals, problem solving and system design.",
        "tags": ["Tech round", "DSA", "System design"],
        "scenario": "tech_interview",
        "keyterms": ["Python", "Java", "JavaScript", "TypeScript", "Django", "Flask", "FastAPI", "Spring Boot",
                     "React", "Angular", "Node.js", "PostgreSQL", "MySQL", "MongoDB", "Redis", "Kafka",
                     "Docker", "Kubernetes", "AWS", "Azure", "REST API", "microservices", "load balancer",
                     "linked list", "binary search", "hash map", "time complexity", "OOPs", "DSA"],
        "color": "#0d9488",
        "sarvam_speaker": "rohan",
        "edge": _EDGE_MALE,
        "greeting": {
            "en": "Hi, welcome! I'm Rohan, and I'll be your technical interviewer today. "
                  "We'll talk about your projects and some core concepts. "
                  "Before we begin, which role and tech stack are you preparing for?",
            "hi": "नमस्ते, स्वागत है! मैं रोहन हूँ, आज आपका टेक्निकल इंटरव्यू मैं लूँगा। "
                  "शुरू करने से पहले बताइए, आप किस रोल और टेक स्टैक की तैयारी कर रहे हैं?",
        },
        "suggestions": [
            "I'm preparing for a Python backend developer role",
            "Let me explain my final year project",
            "Can you ask me a DSA question?",
            "Ask me a system design question",
            "How did I do so far?",
        ],
        "goals": [
            ("Role & tech stack", ["tech stack", "role", "preparing for", "language", "framework"]),
            ("Project deep-dive", ["project", "built", "architecture of your"]),
            ("CS fundamentals", ["oops", "object oriented", "database", "sql", "operating system", "network", "api", "rest"]),
            ("Problem solving", ["algorithm", "complexity", "array", "string", "linked list", "tree", "approach", "big o"]),
            ("System design", ["design a", "system design", "scale", "cache", "load balancer", "microservice"]),
            ("Feedback & wrap-up", ["feedback", "questions for me", "any questions", "how did i do", "overall"]),
        ],
    },
    "vikram": {
        "id": "vikram",
        "category": "interview",
        "name": "Vikram Rao",
        "short_name": "Vikram",
        "gender": "male",
        "role": "Hiring Manager",
        "tagline": "Managerial round: ownership, teamwork, prioritisation and leadership scenarios.",
        "tags": ["Manager round", "Experienced", "Leadership"],
        "scenario": "manager_interview",
        "keyterms": ["stakeholder", "deadline", "sprint", "Agile", "Scrum", "prioritise", "delegate", "STAR"],
        "color": "#7c3aed",
        "sarvam_speaker": "aditya",
        "edge": _EDGE_MALE,
        "greeting": {
            "en": "Good to meet you! I'm Vikram, the hiring manager for this role. "
                  "This round is about how you work with people and handle real situations. "
                  "Could you walk me through your career journey so far?",
            "hi": "आपसे मिलकर अच्छा लगा! मैं विक्रम हूँ, इस रोल का हायरिंग मैनेजर। "
                  "क्या आप मुझे अब तक के अपने करियर के बारे में बताएँगे?",
        },
        "suggestions": [
            "I have 3 years of experience in a startup",
            "I once led a project that was behind schedule",
            "I handle conflicts by talking openly",
            "Where do you see me in five years?",
            "How did I do so far?",
        ],
        "goals": [
            ("Career journey", ["career", "journey", "experience", "current role", "करियर"]),
            ("Ownership example", ["ownership", "took responsibility", "owned", "initiative"]),
            ("Teamwork & conflict", ["team", "conflict", "disagree", "colleague", "stakeholder"]),
            ("Prioritisation", ["prioriti", "deadline", "pressure", "multiple tasks", "trade-off"]),
            ("Leadership & goals", ["lead", "mentor", "five years", "5 years", "goal", "growth"]),
            ("Feedback & wrap-up", ["feedback", "questions for me", "any questions", "how did i do", "overall"]),
        ],
    },
    # ── Business buddies (original scenarios) ────────────────────────────
    "priya": {
        "id": "priya",
        "category": "business",
        "name": "Priya",
        "short_name": "Priya",
        "gender": "female",
        "role": "Presale Advisor",
        "tagline": "Understands your business, team and challenges, then sets up a product demo.",
        "tags": ["Presale", "Discovery", "Demo booking"],
        "scenario": "presale",
        "color": "#db2777",
        "sarvam_speaker": "priya",
        "edge": _EDGE_FEMALE,
        "greeting": {
            "en": "Namaste and welcome! I'm Priya, your presale advisor. "
                  "You can speak in English or Hindi, whichever is comfortable. "
                  "Could you tell me a little about your business?",
            "hi": "नमस्ते और स्वागत है! मैं प्रिया हूँ। आप हिंदी या इंग्लिश में बात कर सकते हैं। "
                  "अपने बिज़नेस के बारे में थोड़ा बताइए।",
        },
        "suggestions": [
            "Tell me about the product",
            "We are in the retail industry",
            "We have a team of 150 employees",
            "I want to schedule a demo",
            "क्या आप हिंदी में बात कर सकती हैं?",
        ],
        "goals": None,  # uses ConversationManager's built-in presale goals
        "goal_labels": ["Greeting & Welcome", "Identify Target Industry", "Determine Team Size",
                        "Discover Key Pain Points", "Offer Product Demo"],
    },
    "arjun": {
        "id": "arjun",
        "category": "business",
        "name": "Arjun",
        "short_name": "Arjun",
        "gender": "male",
        "role": "Sales Consultant",
        "tagline": "Walks you through features, handles objections and books the closing call.",
        "tags": ["Sales", "Objections", "Features"],
        "scenario": "sales",
        "color": "#ea580c",
        "sarvam_speaker": "advait",
        "edge": _EDGE_MALE,
        "greeting": {
            "en": "Namaste! I'm Arjun from the sales team. "
                  "I'd love to understand what you're using today and show you how we can help. "
                  "What tools does your team currently use?",
            "hi": "नमस्ते! मैं अर्जुन हूँ, सेल्स टीम से। "
                  "आपकी टीम अभी कौन से टूल्स इस्तेमाल करती है?",
        },
        "suggestions": [
            "What integrations do you have?",
            "It is too expensive for us",
            "We are currently using Excel sheets",
            "Show me the reporting features",
            "क्या मैं एक डेमो कॉल बुक कर सकता हूँ?",
        ],
        "goals": None,
        "goal_labels": ["Greeting & Introduction", "Assess Current Solution", "Detail Product Features",
                        "Handle Core Objections", "Schedule Closing Call"],
    },
    "meera": {
        "id": "meera",
        "category": "business",
        "name": "Meera",
        "short_name": "Meera",
        "gender": "female",
        "role": "Marketing Specialist",
        "tagline": "Shares case studies and resources and helps you decide when to talk to sales.",
        "tags": ["Marketing", "Case studies", "Nurture"],
        "scenario": "marketing",
        "color": "#16a34a",
        "sarvam_speaker": "kavya",
        "edge": _EDGE_FEMALE,
        "greeting": {
            "en": "Hello and welcome back! I'm Meera from the marketing team. "
                  "What business goals are you focusing on this quarter?",
            "hi": "नमस्ते, फिर से स्वागत है! मैं मीरा हूँ, मार्केटिंग टीम से। "
                  "इस क्वार्टर आपके बिज़नेस गोल्स क्या हैं?",
        },
        "suggestions": [
            "Do you have any case studies?",
            "We want to improve lead generation",
            "Can you email me the details?",
            "Not ready for sales yet",
            "क्या आप मुझे कोई केस स्टडी शेयर करेंगी?",
        ],
        "goals": None,
        "goal_labels": ["Greeting & Re-engage", "Discover Business Goals", "Share Case Study/Resource",
                        "Gauge Sales Readiness", "Collect Contact Details"],
    },
}

DEFAULT_BUDDY = "ananya"


# Old scenario-based URLs (/ws/presale etc.) keep working.
_ALIASES = {"presale": "priya", "sales": "arjun", "marketing": "meera"}


def get_buddy(buddy_id: str | None) -> dict:
    buddy_id = _ALIASES.get(buddy_id or "", buddy_id or "")
    return BUDDIES.get(buddy_id, BUDDIES[DEFAULT_BUDDY])


def fillers(lang: str) -> List[str]:
    return _FILLERS.get(lang, _FILLERS["en"])


def goal_labels(buddy: dict) -> List[str]:
    if buddy.get("goals"):
        return [label for label, _ in buddy["goals"]]
    return list(buddy.get("goal_labels", []))


def public_buddies() -> List[dict]:
    """Buddy data safe to send to the browser."""
    out = []
    for b in BUDDIES.values():
        out.append({
            "id": b["id"],
            "category": b["category"],
            "name": b["name"],
            "short_name": b["short_name"],
            "gender": b["gender"],
            "role": b["role"],
            "tagline": b["tagline"],
            "tags": b["tags"],
            "color": b["color"],
            "suggestions": b["suggestions"],
            "goals": goal_labels(b),
        })
    return out
