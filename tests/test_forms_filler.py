"""
engine/forms/filler.py without a browser: which option a typed value picks, what is typed into a country /
location picker, and whose answers are remembered. (The browser side is in tests/test_wellfound_apply_flow.py.)
"""

import pytest

from engine.forms import filler

COUNTRIES = ["British Indian Ocean Territory", "Indiana, USA", "India", "Indonesia"]


@pytest.mark.parametrize("value, options, picked", [
    ("India", COUNTRIES, "India"),                                    # exact, never the first that contains it
    ("india", ["British Indian Ocean Territory", "India (IN)"], "India (IN)"),   # starts with it, whole word
    ("Goa", ["Goalpara, Assam", "Goa, India"], "Goa, India"),         # "Goalpara" only starts with the letters
    ("Delhi", ["Delhi Cantonment", "New Delhi, India"], "Delhi Cantonment"),
    ("Delhi NCR", ["New Delhi, India", "Gurugram (Delhi NCR), India"], "Gurugram (Delhi NCR), India"),
    ("Bengal", ["West Bengal, India"], "West Bengal, India"),         # a whole word anywhere
    ("Bengal", ["Bengaluru, Karnataka"], "Bengaluru, Karnataka"),     # last: anywhere at all
    ("Pune", ["Mumbai", "Delhi"], None),
    ("", COUNTRIES, None),
])
def test_the_best_match_for_a_typed_value(value, options, picked):
    hit = filler.best_match(value, options)
    assert (options[hit] if hit is not None else None) == picked


@pytest.mark.parametrize("question, typed", [
    ("Country*", ["India"]),
    ("Country code", ["India"]),
    ("Where are you located?*", ["Bahadurgarh", "Haryana", "Delhi NCR", "India"]),
    ("Current city", ["Bahadurgarh", "Haryana", "Delhi NCR", "India"]),
    ("How did you hear about us?", []),
])
def test_what_is_typed_into_a_country_or_location_picker(question, typed):
    p = {"country": "India", "current_location": "Bahadurgarh, Haryana (Delhi NCR)"}
    assert filler.typed_values(question, p) == typed


def test_answers_are_remembered_per_person():
    filler.forget_answers()
    a = filler.run_memory({"name": "A", "email": "a@example.com"})
    a["key"] = "Yes"
    assert filler.run_memory({"name": "A", "email": "a@example.com"}) == {"key": "Yes"}
    assert filler.run_memory({"name": "B", "email": "b@example.com"}) == {}    # another profile: its own answers
    filler.forget_answers()
    assert filler.run_memory({"name": "A", "email": "a@example.com"}) == {}


def test_a_navigation_error_is_recognised():
    assert filler.is_nav_error(Exception("Page.evaluate: Execution context was destroyed, most likely because of a "
                                         "navigation"))
    assert not filler.is_nav_error(Exception("Timeout 3000ms exceeded"))
