import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "daily"))
import common as c  # noqa: E402


def test_titles_stop_shouting_but_keep_names_and_numbers():
    assert c.nice("\"GRANDPA, I'M IN JAIL!\"") == "\"Grandpa, I'm in jail!\""
    assert c.nice("SHE THREW HER OUT OF SEAT 1A. THE DJ SAW IT") == "She threw her out of seat 1A. The DJ saw it"
