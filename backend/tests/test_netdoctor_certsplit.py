"""net-doctor.sh must split `openssl s_client -showcerts` output into one valid PEM per certificate.
Regression: the old awk kept writing the trailing "---/Subject/..." lines into cN.pem (re-opening and truncating it),
which produced "Could not read certificate from c2.pem / Unable to load certificate"."""
import re, shutil, subprocess, pathlib, pytest

DOCTOR = pathlib.Path(__file__).resolve().parents[2] / "docker" / "net-doctor.sh"


@pytest.mark.skipif(not shutil.which("awk") or not shutil.which("openssl"), reason="needs awk and openssl")
def test_each_split_file_is_one_valid_certificate(tmp_path):
    src = DOCTOR.read_text()
    m = re.search(r"awk -v d=\"\$tmpd\" '([^']+)'", src)
    assert m, "awk splitter not found"
    key = tmp_path / "k.pem"; crt = tmp_path / "c.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(crt), "-subj", "/CN=t", "-days", "2"], check=True, capture_output=True)
    pem = crt.read_text()
    stream = f"---\nCertificate chain\n 0 s:/CN=a\n{pem}---\nServer certificate\n{pem}subject=/CN=a\nissuer=/CN=a\n---\n"
    out = tmp_path / "o"; out.mkdir()
    subprocess.run(["awk", "-v", f"d={out}", m.group(1)], input=stream, text=True, check=True)
    files = sorted(out.glob("c*.pem"))
    assert len(files) == 2
    for f in files:
        assert subprocess.run(["openssl", "x509", "-in", str(f), "-noout"], capture_output=True).returncode == 0
