"""The package's own scripts (packaging/files), as far as they can run without being root."""
import re
import subprocess
from pathlib import Path

FILES = Path(__file__).resolve().parents[1] / "packaging" / "files"


def test_postinst_points_an_old_package_source_at_the_icenux_repository(tmp_path):
    """A source list written while the repository lived under another account is moved to its address of today;
    one that is right already, and lines of other repositories, stay as they are."""
    script = (FILES / "postinst.sh").read_text()
    expression = re.search(r"sed -i '(s#[^']+)'", script).group(1)
    source = tmp_path / "icenux.list"
    source.write_text(
        "# the Icenux repository\n"
        "deb [signed-by=/usr/share/keyrings/icenux.asc] https://nekdo.github.io/icenux/apt ./\n"
        "deb https://git.example.ts.net/icenux/apt ./\n")
    for _again in range(2):  # every upgrade runs it again
        subprocess.run(["sed", "-i", expression, str(source)], check=True)
        assert source.read_text() == (
            "# the Icenux repository\n"
            "deb [signed-by=/usr/share/keyrings/icenux.asc] https://icenux.github.io/icenux/apt ./\n"
            "deb https://git.example.ts.net/icenux/apt ./\n")
    assert "https://icenux.github.io/icenux/" in (FILES / "icenux.list").read_text()
