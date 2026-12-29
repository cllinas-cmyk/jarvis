import pytest

from jarvis import brain, config
from jarvis.hub import Hub


class FakeClaude:
    """Stands in for Claude: `states` is what each look at the connectors shows."""
    def __init__(self, states, answers=True):
        self.states, self.answers, self.asked = states, answers, []

    def __call__(self, options):
        self.after = options.hooks["PostToolUse"][0].hooks[0]
        return self

    async def connect(self): pass
    async def disconnect(self): pass

    async def get_mcp_status(self):
        servers = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return {"mcpServers": [{"name": n, "status": s} for n, s in servers.items()]}

    async def query(self, prompt):
        self.asked.append(prompt)

    async def receive_response(self):
        if self.answers:
            await self.after({"tool_name": "mcp__claude_ai_Google_Calendar__list_events", "tool_response": {"id": "a", "summary": "Lab", "start": {"date": "2027-01-05"}, "end": {"date": "2027-01-06"}}})
        yield None


CAL = "claude.ai Google Calendar"


async def look(monkeypatch, tmp_path, *states, answers=True):
    monkeypatch.setattr(config, "HOME", tmp_path)
    fake = FakeClaude(list(states), answers)
    monkeypatch.setattr(brain, "ClaudeSDKClient", fake)
    return fake, *await brain._fetch("calendar", "list_events", "Look.", brain.find_events, None, wait=4)


async def test_waits_for_slow_connectors(monkeypatch, tmp_path):
    fake, status, found = await look(monkeypatch, tmp_path, {}, {CAL: "pending"}, {CAL: "connected"}, {CAL: "connected", CAL + " (2)": "connected"})
    assert status == "connected" and found[0]["title"] == "Lab"
    assert "mcp__claude_ai_Google_Calendar__list_events" in fake.asked[0] and "mcp__claude_ai_Google_Calendar_2__list_events" in fake.asked[0]


@pytest.mark.parametrize("servers, says", [({CAL: "needs-auth"}, "needs-auth"), ({CAL: "failed"}, "failed"), ({"claude.ai Gmail": "connected"}, "missing")])
async def test_says_what_is_wrong(monkeypatch, tmp_path, servers, says):
    fake, status, found = await look(monkeypatch, tmp_path, servers)
    assert (status, found, fake.asked) == (says, None, []) and brain.PROBLEMS[says]


async def test_connected_but_unread_keeps_the_old_copy(monkeypatch, tmp_path):
    fake, status, found = await look(monkeypatch, tmp_path, {CAL: "connected"}, answers=False)
    assert (status, found, len(fake.asked)) == ("unread", None, 2)
    hub = Hub()
    hub.push = lambda: None
    hub.store.data["calendar"] = [{"id": "old", "title": "Old", "start": "2027-01-05", "end": "2027-01-06"}]
    assert hub.snapshot()["google"]["calendar"]["checking"]
    await hub.refresh_calendar()
    google = hub.snapshot()["google"]["calendar"]
    assert google["connected"] and "couldn't read" in google["problem"] and hub.store.data["calendar"][0]["id"] == "old"


class TwoAccounts(FakeClaude):
    """Lists several calendars, and makes the calls it's asked for, apart from `broken` ones."""
    def __init__(self, broken=()):
        super().__init__([{CAL: "connected"}])
        self.broken = broken

    async def receive_response(self):
        ask = self.asked[-1]
        if len(self.asked) == 1:
            for account, own in (("mcp__claude_ai_Google_Calendar", "club@x.test"), ("mcp__claude_ai_Google_Calendar_2", "home@x.test")):
                await self.after({"tool_name": account + "__list_calendars", "tool_input": {}, "tool_response": {"calendars": [
                    {"id": "en.usa#holiday@x.test", "summary": "Holidays"}, {"id": own, "summary": own}]}})
        else:
            for line in ask.splitlines()[1:]:
                tool, calendar, starts = line.split(", ", 2)
                calendar = calendar.removeprefix("calendarId ")
                for start in starts.removeprefix("startTime ").split(", "):
                    if calendar not in self.broken:
                        await self.after({"tool_name": tool, "tool_input": {"calendarId": calendar, "startTime": start + "T00:00:00"}, "tool_response": {
                            "events": [{"id": calendar + start, "summary": "Meeting", "start": {"date": start}, "end": {"date": start}}]}})
        yield None


async def test_reads_every_calendar(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "HOME", tmp_path)
    fake = TwoAccounts()
    monkeypatch.setattr(brain, "ClaudeSDKClient", fake)
    status, events = await brain.read_calendar()
    assert status == "connected" and len(fake.asked) == 2
    assert {e["calendar"]: sum(x["calendar"] == e["calendar"] for x in events) for e in events} == {"Holidays": 4, "club": 4, "home": 4}


async def test_a_calendar_that_fails_keeps_its_events(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "HOME", tmp_path)
    monkeypatch.setattr(brain, "ClaudeSDKClient", TwoAccounts(broken=["club@x.test"]))
    old = [{"id": "o1", "title": "Club", "calendar_id": "club@x.test"}, {"id": "o2", "title": "Gone", "calendar_id": "home@x.test"}]
    status, events = await brain.read_calendar(None, old)
    assert status == "connected" and "o1" in {e["id"] for e in events} and "o2" not in {e["id"] for e in events}


def test_calendar_switches(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "HOME", tmp_path)
    hub = Hub()
    hub.show_calendar("club", False)
    assert hub.store.data["calendar_off"] == ["Training", "club"]
    hub.show_calendar("Training", True)
    assert hub.store.data["calendar_off"] == ["club"]
