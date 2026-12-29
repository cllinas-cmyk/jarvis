"""Mail, Messages and Contacts on this Mac, so every email account in the Mail app works with no extra passwords.

Reading texts needs Full Disk Access, because that's where macOS keeps the Messages history. It's opened read-only.
"""
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3
import subprocess

DATABASE = Path.home() / "Library/Messages/chat.db"
APPLE_EPOCH = 978307200

MAIL_LIST = """function run(argv) {
  const [count, words] = [Number(argv[0]), (argv[1] || '').toLowerCase()];
  const Mail = Application('Mail'), box = Mail.inbox.messages, total = box.length, out = [];
  for (let i = 0; i < Math.min(total, words ? 400 : count) && out.length < count; i++) {
    const m = box[i], subject = m.subject() || '', from = m.sender() || '';
    if (words && !(subject + ' ' + from).toLowerCase().includes(words)) continue;
    out.push({id: m.id(), subject, from, date: m.dateReceived().toISOString(), unread: !m.readStatus(),
      account: m.mailbox().account().name()});
  }
  return JSON.stringify({unread: Mail.inbox.unreadCount(), messages: out,
    addresses: Mail.accounts().map(a => ({account: a.name(), email: (a.emailAddresses() || [])[0] || ''}))});
}"""
MAIL_READ = """function run(argv) {
  const found = Application('Mail').inbox.messages.whose({id: Number(argv[0])});
  if (!found.length) return JSON.stringify(null);
  const m = found[0];
  return JSON.stringify({subject: m.subject(), from: m.sender(), date: m.dateReceived().toISOString(),
    to: m.toRecipients().map(r => r.address()), text: (m.content() || '').slice(0, 15000)});
}"""
MAIL_SEND = """function run(argv) {
  const [to, subject, body, from] = argv, Mail = Application('Mail');
  const m = Mail.OutgoingMessage({subject, content: body, visible: false});
  Mail.outgoingMessages.push(m);
  for (const address of to.split(',')) m.toRecipients.push(Mail.Recipient({address}));
  if (from) m.sender = from;
  m.send();
  return JSON.stringify(true);
}"""
CONTACTS = """function run(argv) {
  const out = [], strip = s => s.replace(/[^\\d+]/g, '');
  for (const p of Application('Contacts').people.whose({name: {_contains: argv[0]}})().slice(0, 8))
    out.push({name: p.name(), phones: p.phones().map(x => strip(x.value())), emails: p.emails().map(x => x.value())});
  return JSON.stringify(out);
}"""
EVERYONE = """function run() {
  const people = Application('Contacts').people;
  return JSON.stringify([people.name(), people.phones.value(), people.emails.value()]);
}"""
TEXT_SEND = """on run {target, words, known}
  tell application "Messages"
    if known is "yes" then
      send words to chat id target
    else
      set service to first account whose service type is iMessage and enabled is true
      send words to participant target of service
    end if
  end tell
end run"""


class MacError(ValueError):
    """Something to tell the user, in plain words."""


def _script(app: str, source: str, *args: str, language: str = "JavaScript", timeout: int = 60):
    try:
        done = subprocess.run(["osascript", "-l", language, "-e", source, *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        raise MacError("That only works on a Mac.") from e
    except subprocess.TimeoutExpired as e:
        raise MacError(f"{app} took too long to answer. Open it, check for a permission pop-up, and try again.") from e
    if done.returncode:
        print(f"[mac] {app}: {done.stderr.strip()[:300]}")
        if "-1743" in done.stderr or "not allowed" in done.stderr.lower():
            raise MacError(f"macOS is blocking me from {app}. Turn it on in System Settings, Privacy and Security, Automation, Jarvis.")
        raise MacError(f"{app} couldn't do that.")
    return json.loads(done.stdout) if language == "JavaScript" else None


def mail_list(count: int = 15, words: str = "") -> dict:
    found = _script("Mail", MAIL_LIST, str(count), words, timeout=90)
    for m in found["messages"]:
        m["date"] = datetime.fromisoformat(m["date"].replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%dT%H:%M")
    return found


def mail_read(message_id: int) -> dict:
    message = _script("Mail", MAIL_READ, str(int(message_id)))
    if not message:
        raise MacError("That email isn't in the inbox any more.")
    return message


def mail_send(to: list[str], subject: str, body: str, sender: str = "") -> None:
    _script("Mail", MAIL_SEND, ",".join(to), subject, body, sender)


def contacts(name: str) -> list[dict]:
    return _script("Contacts", CONTACTS, name)


def _decode(blob: bytes | None) -> str:
    """Newer messages keep their words inside an archived object instead of the text column."""
    if not blob or b"NSString" not in blob:
        return ""
    rest = blob.split(b"NSString", 1)[1]
    mark = rest.find(b"+")
    if mark < 0:
        return ""
    rest = rest[mark + 1:]
    size, skip = rest[0], 1
    if size == 0x81:
        size, skip = int.from_bytes(rest[1:3], "little"), 3
    elif size == 0x82:
        size, skip = int.from_bytes(rest[1:5], "little"), 5
    return rest[skip:skip + size].decode(errors="replace")


def _query(sql: str, *args) -> list[tuple]:
    try:
        db = sqlite3.connect(f"file:{DATABASE}?mode=ro", uri=True, timeout=5)
        try:
            return db.execute(sql, args).fetchall()
        finally:
            db.close()
    except sqlite3.Error as e:
        print(f"[texts] {e}")
        raise MacError("macOS is keeping your texts private. Turn on Jarvis in System Settings, Privacy and Security, "
                       "Full Disk Access, then reopen me.") from e


def _tail(number: str) -> str:
    digits = re.sub(r"\D", "", number)
    return digits[-10:] if len(digits) >= 10 else number.casefold()


def names() -> dict[str, str]:
    """Phone numbers and emails to contact names. Empty if Contacts isn't allowed."""
    if not _names:
        try:
            for name, phones, emails in zip(*_script("Contacts", EVERYONE)):
                _names.update({_tail(x): name for x in [*(phones or []), *(emails or [])] if x})
        except MacError:
            _names[""] = ""  # don't ask again until Jarvis restarts
    return _names


_names: dict[str, str] = {}


def texts(count: int = 20, handle: str = "") -> list[dict]:
    """The newest texts, oldest last. With a handle (a phone number or email), just that person's."""
    rows = _query("""SELECT m.text, m.attributedBody, m.is_from_me, m.is_read, m.date, h.id, c.guid, c.display_name
                     FROM message m JOIN chat_message_join j ON j.message_id = m.ROWID JOIN chat c ON c.ROWID = j.chat_id
                     LEFT JOIN handle h ON h.ROWID = m.handle_id
                     WHERE m.associated_message_type = 0 ORDER BY m.date DESC LIMIT ?""", 3000 if handle else count * 3)
    out, known = [], names()
    for text, blob, mine, read, when, who, guid, group in rows:
        person, other = who or guid.split(";")[-1], guid.split(";")[-1]
        if handle and (group or _tail(other) != _tail(handle)):
            continue
        if words := (text or _decode(blob)).replace("\ufffc", "").strip():
            out.append({"from": "me" if mine else known.get(_tail(person), person), "chat": group or known.get(_tail(other), other),
                        "number": "" if group else other, "text": words[:1000],
                        "unread": not mine and not read,
                        "date": datetime.fromtimestamp(when / 1e9 + APPLE_EPOCH).strftime("%Y-%m-%dT%H:%M")})
        if len(out) == count:
            break
    return out


def text_send(to: str, words: str) -> None:
    """Uses the existing conversation if there is one, which also covers green-bubble chats."""
    guid = ""
    try:
        guid = next((g for (g,) in _query("SELECT guid FROM chat WHERE style = 45 ORDER BY ROWID DESC")
                     if _tail(g.split(";")[-1]) == _tail(to)), "")
    except MacError:
        pass  # sending works without permission to read
    _script("Messages", TEXT_SEND, guid or to, words, "yes" if guid else "no", language="AppleScript")
