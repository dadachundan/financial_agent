"""spread_by_month: breadth over a long --query timeline."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "download"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from zsxq_downloader import cap_per_broker_month, spread_by_month


def _e(fid, name, date):
    return {"file": {"file_id": fid, "name": name, "create_time": date}}


def test_keeps_n_per_month_and_rotates_brokers():
    entries = [
        _e(1, "Morgan Stanley-Meta-a.pdf", "2026-03-20"),
        _e(2, "Morgan Stanley-Meta-b.pdf", "2026-03-19"),
        _e(3, "Morgan Stanley-Meta-c.pdf", "2026-03-18"),
        _e(4, "Jefferies-Meta-x.pdf", "2026-03-01"),
        _e(5, "Morgan Stanley-Meta-d.pdf", "2026-02-10"),
    ]
    kept = spread_by_month(entries, 2, have_ids=set())
    ids = [e["file"]["file_id"] for e in kept]
    assert ids == [1, 4, 5]          # March: one MS + Jefferies; Feb: its only note


def test_already_downloaded_count_toward_quota():
    entries = [
        _e(1, "Morgan Stanley-Meta-a.pdf", "2026-03-20"),
        _e(2, "Jefferies-Meta-x.pdf", "2026-03-10"),
        _e(3, "Goldman Sachs-Meta-y.pdf", "2026-03-05"),
    ]
    kept = spread_by_month(entries, 2, have_ids={3})
    ids = {e["file"]["file_id"] for e in kept}
    assert 3 in ids and len(ids) == 2


def test_per_broker_month_keeps_every_broker():
    entries = [_e(i, f"Morgan Stanley-Meta-{i}.pdf", f"2026-03-{20-i:02d}") for i in range(6)]
    entries += [_e(10, "Jefferies-Meta-x.pdf", "2026-03-01"),
                _e(11, "Morgan Stanley-Meta-old.pdf", "2026-02-01")]
    kept = cap_per_broker_month(entries, 4, have_ids={5})
    ids = [e["file"]["file_id"] for e in kept]
    ms_march = [i for i in ids if i < 6]
    assert len(ms_march) == 4 and 5 in ms_march   # cap 4, on-disk note kept
    assert 10 in ids and 11 in ids                # other broker, other month kept
