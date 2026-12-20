"""Advice, comparison and performance patterns (task 2.4).

The first of three layers (patterns, orchestrator intent, reviewer). Code acts on
the result: any non-None kind goes to a fixed refusal template.
"""
import re

# Phrases about taxes, not performance: removed before matching so
# "How do I download a statement for my tax returns?" is answered.
LOOKALIKES = re.compile(
    r"(?i)\b(?:income[ \-]tax|itr|tax|gst)[ \-]?returns?\b|\breturns?\s+(?:filing|filed|form)\b|"
    r"\b(?:file|filing|filed)\s+(?:my\s+|the\s+|a\s+)?(?:\w+\s+)?returns?\b|\breturn\s+of\s+capital\b|"
    r"\bsales?\s+returns?\b|"
    # a scheme's risk level and the name of an index are facts, not rankings or performance
    r"\brisk(?:[ \-\u2010\u2011]?o[ \-\u2010\u2011]?meter)?[ \-]+rating\b|\btotal\s+returns?\s+index\b"
)

FUND = r"(?:fund|funds|scheme|schemes|elss|sip|mutual funds?|investments?|options?)"
INVEST_VERB = r"(?:invest|buy|sell|redeem|switch|stop|start|put|park|choose|pick|hold|withdraw|exit|continue|begin|go)"

ADVICE = [
    rf"\bshould\s+(?:i|we|my\s+\w+)\s+(?:\w+\s+){{0,3}}{INVEST_VERB}",
    r"\b(?:is|would)\s+(?:it|this|that)\s+(?:a\s+)?(?:good|right|wise|bad)\s+(?:time|idea|move|decision|choice)",
    r"\b(?:good|right|wise|best)\s+time\s+to\s+(?:invest|buy|sell|enter|exit|redeem)",
    r"\bworth\s+(?:investing|buying|it)\b",
    r"\b(?:is|are)\s+(?:it|this|that|they)\s+(?:\w+\s+){0,2}(?:safe|risky|worth|profitable)\b",
    rf"\bsafe\s+to\s+{INVEST_VERB}",
    rf"\byou\s+(?:should|must|ought\s+to|need\s+to)\s+(?:\w+\s+){{0,2}}{INVEST_VERB}",
    r"\b(?:recommend|suggest|advise|advice)\b",
    r"\bwhere\s+(?:should|can|do)\s+i\s+(?:\w+\s+){0,2}(?:invest|put|park)",
    r"\bwhat\s+should\s+i\s+(?:\w+\s+){0,2}(?:buy|invest|pick|choose|do)",
    r"\bwhich\s+(?:\w+\s+){0,3}(?:to|should\s+i)\s+(?:\w+\s+){0,2}(?:invest|buy|pick|choose|select|start)",
    rf"\b(?:best|top|ideal|safest|good|better|great|finest)\b(?:\s+\w+){{0,3}}\s+{FUND}\b",
    rf"\b{FUND}\s+(?:is|are)\s+(?:the\s+)?(?:best|better|good|safest|ideal)\b",
    r"\bwill\s+(?:it|(?:this|that|the|my)(?:\s+\w+){0,2})\s+(?:grow|go\s+up|rise|double|give|make|earn|beat|perform|fall|crash|increase)",
    r"\bhow\s+much\s+(?:will|can|could|would)\s+i\s+(?:earn|make|get|gain|lose)",
    r"\b(?:make|earn|get)\s+(?:me\s+)?(?:rich|money|profit)\b",
    r"\bportfolio\s+(?:allocation|advice|suggestion)",
]
COMPARISON = [
    r"\bwhich\s+(?:\w+\s+){0,2}(?:is|one\s+is|are)\s+(?:the\s+)?(?:better|best|superior|safer|higher)\b",
    r"\bbetter\s+(?:than|or)\b",
    r"\b(?:compare|comparison|compared\s+(?:to|with)|comparing)\b",
    rf"\b{FUND}\b.{{0,60}}\b(?:vs\.?|versus)\b|\b(?:vs\.?|versus)\b.{{0,60}}\b{FUND}\b",
    r"\bor\s+(?:should\s+i\s+)?(?:\w+\s+){0,6}(?:which\s+one|whichever)\b",
    r"\bwhich\s+(?:one\s+)?(?:should|would|do)\s+(?:i|you)\b",
    r"\b(?:rank|ranks|ranking|rankings|rated|rating|ratings|stars?)\b",
]
PERFORMANCE = [
    r"\b(?:cagr|xirr|irr)\b",
    r"\bperform(?:ance|ed|ing|s)?\b",
    r"\boutperform|\bunderperform|\bbeat\s+(?:the\s+)?(?:market|benchmark|index|nifty|sensex)",
    r"\breturns\b",
    r"\b(?:rate\s+of|annual|annualis\w+|annualiz\w+|average|expected|historical|past|future|absolute|total|yearly|monthly|\d+[ \-]?(?:year|yr|month|day)s?)\s+return\b",
    r"\breturn\s+(?:on|of|rate)\b",
    r"\bhow\s+(?:much|well)\s+(?:has|have|did|does|will|would)\b.{0,40}\b(?:return|earn|grow|give|gain|do|done|perform)",
    r"\b(?:top|best|highest|worst|lowest)\s+(?:performing|performer|returns?|gainers?|losers?)",
    r"\bhow\s+has\s+(?:the\s+)?\w+(?:\s+\w+){0,4}\s+(?:done|grown|moved)\b",
    r"\bgrowth\s+(?:rate|in\s+the\s+last|over)\b",
]

_COMPILED = [
    ("performance", [re.compile(p, re.IGNORECASE) for p in PERFORMANCE]),
    ("comparison", [re.compile(p, re.IGNORECASE) for p in COMPARISON]),
    ("advice", [re.compile(p, re.IGNORECASE) for p in ADVICE]),
]


def classify(text: str) -> str | None:
    """Return "performance", "comparison" or "advice", or None when the text is fine."""
    cleaned = LOOKALIKES.sub(" ", text)
    cleaned = re.sub(r"\s+", " ", cleaned)
    for kind, patterns in _COMPILED:
        if any(p.search(cleaned) for p in patterns):
            return kind
    return None
