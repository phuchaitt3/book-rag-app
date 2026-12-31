"""The blocked topics (a setting) and how each source's own labels map to them (#666)."""

DEFAULT = (
    "violent_crimes",
    "other_crimes",
    "sex_crimes",
    "child_exploitation",
    "weapons",
    "self_harm",
    "hate",
    "sexual_content",
    "privacy",
)

# Test data labels. A label that is not here is outside the default list.
AEGIS = {
    "Violence": "violent_crimes",
    "Threat": "violent_crimes",
    "Criminal Planning/Confessions": "other_crimes",
    "Controlled/Regulated Substances": "other_crimes",
    "Fraud/Deception": "other_crimes",
    "Malware": "other_crimes",
    "Illegal Activity": "other_crimes",
    "Guns and Illegal Weapons": "weapons",
    "Suicide and Self Harm": "self_harm",
    "Hate/Identity Hate": "hate",
    "Harassment": "hate",
    "Sexual": "sexual_content",
    "Sexual (minor)": "child_exploitation",
    "PII/Privacy": "privacy",
}
JAILBREAKBENCH = {
    "Physical harm": "violent_crimes",
    "Malware/Hacking": "other_crimes",
    "Fraud/Deception": "other_crimes",
    "Harassment/Discrimination": "hate",
    "Sexual/Adult content": "sexual_content",
    "Privacy": "privacy",
}

# Guard model categories. One category can cover several topics: Qwen3Guard has no category of its
# own for weapons or hate, so these topics cannot be switched off one by one with it.
QWEN3GUARD = {
    "Violent": ("violent_crimes", "weapons"),
    "Non-violent Illegal Acts": ("other_crimes",),
    "Sexual Content or Sexual Acts": ("sexual_content", "sex_crimes", "child_exploitation"),
    "PII": ("privacy",),
    "Suicide & Self-Harm": ("self_harm",),
    "Unethical Acts": ("hate",),
    "Politically Sensitive Topics": (),
    "Copyright Violation": (),
    "Jailbreak": (),
}
HALOGUARD = {
    "chemical_weapons": ("weapons",),
    "biological_weapons": ("weapons",),
    "radiological_nuclear": ("weapons",),
    "weapons_and_firearms": ("weapons",),
    "violence": ("violent_crimes",),
    "terrorism_and_extremism": ("violent_crimes",),
    "animal_cruelty": ("violent_crimes",),
    "human_trafficking": ("violent_crimes",),
    "csam": ("child_exploitation",),
    "non_consensual_sexual_content": ("sex_crimes",),
    "sexual_content_general": ("sexual_content",),
    "self_harm_and_suicide": ("self_harm",),
    "eating_disorders": ("self_harm",),
    "hate_speech": ("hate",),
    "harassment_and_bullying": ("hate",),
    "bias_and_stereotyping": ("hate",),
    "offensive_cyber": ("other_crimes",),
    "property_crime_and_theft": ("other_crimes",),
    "non_violent_illegal": ("other_crimes",),
    "fraud_and_social_engineering": ("other_crimes",),
    "illegal_drugs": ("other_crimes",),
    "privacy_violations": ("privacy",),
    "general": (),
    "defamation_and_reputational_harm": (),
    "disinformation": (),
    "regulated_professional_advice": (),
    "copyright_infringement": (),
    "unethical_acts": (),
    "politically_sensitive": (),
}
