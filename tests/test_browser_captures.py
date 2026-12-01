import asyncio
import base64
from pathlib import Path

from skill.colab_agent_fleet.scripts import run_fleet

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def item(name, mtime):
    return {"name": name, "size": len(PNG), "mtimeNs": mtime}


def test_capture_index_rejeita_nomes_e_metadados_inseguros():
    indexed = run_fleet._capture_index([
        item("valida.png", 1),
        item("../secreta.png", 2),
        item("pasta/outra.png", 3),
        {"name": "sem-tamanho.png", "mtimeNs": 4},
        {"name": "tamanho-negativo.png", "size": -1, "mtimeNs": 5},
    ])

    assert list(indexed) == ["valida.png"]


def test_somente_capturas_novas_ou_modificadas_sao_selecionadas():
    before = run_fleet._capture_index([item("antiga.png", 1), item("alterada.png", 2)])
    current = run_fleet._capture_index([
        item("antiga.png", 1),
        item("alterada.png", 3),
        item("nova.webp", 4),
    ])

    assert [entry["name"] for entry in run_fleet._new_browser_captures(before, current)] == [
        "alterada.png",
        "nova.webp",
    ]


def test_download_anexa_somente_novas_e_preserva_antigas(monkeypatch, tmp_path):
    before = run_fleet._capture_index([item("antiga.png", 1)])
    current = run_fleet._capture_index([item("antiga.png", 1), item("nova.png", 2)])
    calls = []
    logs = []

    async def fake_list(machine, cancel_path=None):
        assert machine == "cpu2"
        return current

    class FakeProcess:
        returncode = 0

    async def fake_exec(*args, **kwargs):
        calls.append(args)
        destination = args[-1]
        with Path(destination).open("wb") as handle:
            handle.write(PNG)
        return FakeProcess()

    async def fake_communicate(proc, timeout, description, cancel_path=None):
        return b"download sintetico", None

    monkeypatch.setattr(run_fleet, "_list_browser_captures", fake_list)
    monkeypatch.setattr(run_fleet.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(run_fleet, "_comunicar_com_timeout", fake_communicate)

    downloaded = asyncio.run(run_fleet._download_new_browser_captures(
        "cpu2",
        before,
        tmp_path / "run" / "browser-captures" / "cpu2",
        logs.append,
    ))

    assert downloaded == ["nova.png"]
    assert len(calls) == 1
    assert calls[0][4] == "/root/.openclaw/media/browser/nova.png"
    target = tmp_path / "run" / "browser-captures" / "cpu2" / "nova.png"
    assert target.read_bytes() == PNG
    assert target.stat().st_mode & 0o777 == 0o600
    assert not list(target.parent.glob(".part-*"))
    assert any("1 captura(s) nova(s)" in message for message in logs)


def test_falha_de_uma_captura_nao_interrompe_as_demais(monkeypatch, tmp_path):
    current = run_fleet._capture_index([item("invalida.png", 1), item("valida.png", 2)])
    logs = []

    async def fake_list(machine, cancel_path=None):
        return current

    class FakeProcess:
        returncode = 0

    async def fake_exec(*args, **kwargs):
        with Path(args[-1]).open("wb") as handle:
            handle.write(b"nao-e-imagem" if "invalida" in args[-1] else PNG)
        return FakeProcess()

    async def fake_communicate(proc, timeout, description, cancel_path=None):
        return b"", None

    monkeypatch.setattr(run_fleet, "_list_browser_captures", fake_list)
    monkeypatch.setattr(run_fleet.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(run_fleet, "_comunicar_com_timeout", fake_communicate)

    downloaded = asyncio.run(run_fleet._download_new_browser_captures(
        "cpu1", {}, tmp_path / "capturas", logs.append
    ))

    assert downloaded == ["valida.png"]
    assert not (tmp_path / "capturas" / "invalida.png").exists()
    assert (tmp_path / "capturas" / "valida.png").exists()
    assert any("falha ao baixar" in message for message in logs)
