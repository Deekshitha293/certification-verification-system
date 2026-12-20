import pytest

from certverify.names import MATCH, MISMATCH, PARTIAL, UNKNOWN, best_line_similarity, compare_names


@pytest.mark.parametrize("a,b,expected", [
    ("Priya Sharma", "PRIYA SHARMA", MATCH),
    ("Sharma Priya", "Priya Sharma", MATCH),
    ("R. Deekshitha", "Deekshitha R", MATCH),
    ("Deekshitha R", "Deekshitha Ramesh", MATCH),
    ("Mr. Rahul Kumar Verma", "Rahul Verma", MATCH),
    ("José Núñez", "Jose Nunez", MATCH),
    ("Deekshitha", "Deekshitha Ramesh", PARTIAL),
    ("Priya Sharma", "Rahul Verma", MISMATCH),
    ("", "Rahul Verma", UNKNOWN),
])
def test_compare_names(a, b, expected):
    assert compare_names(a, b) == expected


def test_best_line_similarity_handles_wrapped_titles():
    text = "CERTIFICATE OF COMPLETION\nData Analysis with Pandas and\nPython\nInstructors X"
    assert best_line_similarity("Data Analysis with Pandas and Python", text) >= 90
    assert best_line_similarity("Java Masterclass", text) < 60
