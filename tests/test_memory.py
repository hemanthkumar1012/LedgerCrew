from ledgercrew.seed import CLEANING, STATIONERY
from ledgercrew.tools import Toolbox

from .test_workflow import sample


async def test_reason_is_found_next_time(records, runner):
    async with Toolbox() as toolbox:
        run = runner(toolbox)
        await run.check(sample("05_price_raised"), "first")
        result = await run.answer("first", action="approve", note="new paper price agreed",
                                  reviewer="Asha")
        assert result["steps"][-1]["text"] == "reason saved for next time"
        again = sample("05_price_raised").replace("SS/26/213", "SS/26/299")
        again = again.replace("2026-12-05", "2026-12-15")
        result = await run.check(again, "second")
    case = result["__interrupt__"][0].value
    # The old reason is shown, but the same problem still needs a person.
    assert "new paper price agreed" in case["notes"][0]["text"]
    assert {f["code"] for f in case["findings"]} == {"price"}


async def test_closest_note_comes_first_and_vendors_stay_apart(records):
    async with Toolbox() as toolbox:
        for case_id, vendor, text in [
            ("a", STATIONERY, "bank account changed, supplier confirmed by phone"),
            ("b", STATIONERY, "paper price raised, agreed by the purchase team"),
            ("c", CLEANING, "paper price raised"),
        ]:
            await toolbox.call("save_note", case_id=case_id, vendor_gstin=vendor, text=text)
        notes = (await toolbox.call(
            "recall_notes", vendor_gstin=STATIONERY, about="price of paper raised"))["notes"]
    assert [n["case_id"] for n in notes] == ["b", "a"]


async def test_saving_a_note_twice_keeps_one(records):
    async with Toolbox() as toolbox:
        args = {"case_id": "a", "vendor_gstin": STATIONERY, "text": "late delivery"}
        assert (await toolbox.call("save_note", **args))["saved"]
        assert not (await toolbox.call("save_note", **args))["saved"]


async def test_case_is_finished_even_if_memory_is_down(records, runner, monkeypatch):
    async with Toolbox() as toolbox:
        run = runner(toolbox)
        await run.check(sample("05_price_raised"))
        call = toolbox.call

        async def broken(tool, **args):
            if tool == "save_note":
                raise ConnectionError
            return await call(tool, **args)

        monkeypatch.setattr(toolbox, "call", broken)
        result = await run.answer(action="approve", note="agreed")
    assert result["outcome"]["status"] == "approved"
    assert "not saved" in result["steps"][-1]["text"]
