"""Permission gates, error redaction, ship-update checks, and the LLM rate limit.

Run from the repo root:

    python tests/test_security.py
"""
import asyncio
import importlib.util
import inspect
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DISCORD_TOKEN", "test-token")
os.environ.setdefault("RP_CHANNEL_ID", "1")
os.environ.setdefault("LLM_BASE_URL", "")
os.environ.setdefault("XAI_API_KEY", "")

from npcs import general_quarters_1mc  # noqa: E402
from ship import ShipState  # noqa: E402


def check(name, cond):
    if not cond:
        raise AssertionError(name)
    print(f"  ok  {name}")


class _Role:
    def __init__(self, name, role_id=None):
        self.name = name
        self.id = role_id


class _Perms:
    def __init__(self, manage=False, admin=False):
        self.manage_messages = manage
        self.administrator = admin


class _Member:
    def __init__(self, role, manage=False, admin=False, role_id=None, user_id=7):
        self.roles = [_Role(role, role_id)]
        self.id = user_id
        self.name = "tester"
        self.display_name = "Tester"
        self.guild_permissions = _Perms(manage, admin)


def _cloud():
    path = ROOT / "deploy" / "make_cloud_init.py"
    spec = importlib.util.spec_from_file_location("make_cloud_init_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_channels_and_roles():
    print("channels and roles")
    import bot

    seaman = _Member("Seaman")
    lieutenant = _Member("Lieutenant")
    by_id = _Member("Seaman", role_id=4242, user_id=42)
    admin_role = _Member("Seaman", role_id=4343, user_id=43)
    stranger = _Member("Seaman", role_id=9999, user_id=44)
    mod = _Member("Seaman", manage=True)
    discord_admin = _Member("Seaman", admin=True)

    check("rp channel allowed", bot.in_rp_channel(1))
    check("other channel blocked", not bot.in_rp_channel(999001))
    check("missing channel blocked", not bot.in_rp_channel(None))
    check("slash outside explains itself", bot.slash_block_reason(999001) == bot._RP_ONLY)
    check("slash inside is allowed", bot.slash_block_reason(1) is None)

    class _Resp:
        def __init__(self):
            self.sent = None

        def is_done(self):
            return False

        async def send_message(self, content, ephemeral=False):
            self.sent = (content, ephemeral)

    class _Inter:
        def __init__(self, channel_id):
            self.channel_id = channel_id
            self.response = _Resp()

    blocked = _Inter(999001)

    async def _drive():
        blocked_ok = await bot.bot.tree.interaction_check(blocked)
        allowed_ok = await bot.bot.tree.interaction_check(_Inter(1))
        return blocked_ok, allowed_ok

    blocked_ok, allowed_ok = asyncio.run(_drive())
    check("slash check blocks other channels", blocked_ok is False)
    check("slash check tells only that user", blocked.response.sent == (bot._RP_ONLY, True))
    check("slash check allows the rp channel", allowed_ok is True)

    orig_off = bot.config.OFFICER_ROLE_IDS
    orig_admin = bot.config.ADMIN_ROLE_IDS
    orig_ids = set(bot.config.RP_CHANNEL_IDS)
    orig_plot = bot.config.PLOT_FILE
    orig_plots = bot._plots
    cid = 888001
    try:
        bot.config.OFFICER_ROLE_IDS = {4242}
        bot.config.ADMIN_ROLE_IDS = {4343}
        check("rank name still orders when ids are set", bot.member_may_order(lieutenant))
        check("rank name still manages when ids are set", bot.can_manage_memory(lieutenant))
        check("officer role id orders", bot.member_may_order(by_id))
        check("officer role id manages", bot.can_manage_memory(by_id))
        check("officer role id is command in the prompt",
              "command authority" in bot.authority_for(by_id).lower())
        check("plain seaman is not given command", "NO authority" in bot.authority_for(seaman))
        check("admin role id manages", bot.can_manage_memory(admin_role))
        check("admin role id does not steer", not bot.member_may_order(admin_role))
        check("unknown role id does not manage", not bot.can_manage_memory(stranger))
        check("unknown role id does not steer", not bot.member_may_order(stranger))
        check("seaman name does not manage", not bot.can_manage_memory(seaman))
        check("manage messages still manages", bot.can_manage_memory(mod))
        check("manage messages does not steer", not bot.member_may_order(mod))
        check("administrator perm manages", bot.can_manage_memory(discord_admin))
        check("administrator perm does not steer", not bot.member_may_order(discord_admin))

        with tempfile.TemporaryDirectory() as tmp:
            bot.config.PLOT_FILE = str(Path(tmp) / "plot.json")
            bot.config.RP_CHANNEL_IDS = {cid}
            bot._plots = {}
            check("prefix outside the rp channel is silent",
                  bot.plot_command_result(1, None, seaman) is None)
            shown = bot.plot_command_result(cid, None, seaman)
            check("tester can show the plot", shown is not None and "Contacts: none" in shown)
            refused = bot.plot_command_result(cid, "clear", seaman)
            check("seaman cannot clear", refused == bot._MEMORY_DENIED)
            cs = bot.channel_state(cid)
            cs.plot.ingest("*surface contact bearing 270 at 12nm*", "player")
            cleared = bot.plot_command_result(cid, "clear", by_id)
            check("officer role id cleared", cleared == "Plot cleared." and not cs.plot.contacts)
            cs.plot.ingest("*surface contact bearing 270 at 12nm*", "player")
            wiped = bot.plot_command_result(cid, "wipe", admin_role)
            check("admin role id wiped", wiped == "Plot cleared." and not cs.plot.contacts)
            cs.plot.ingest("*surface contact bearing 090*", "player")
            by_name = bot.plot_command_result(cid, "clear", lieutenant)
            check("rank-name officer still clears", by_name == "Plot cleared." and not cs.plot.contacts)
    finally:
        bot.config.OFFICER_ROLE_IDS = orig_off
        bot.config.ADMIN_ROLE_IDS = orig_admin
        bot.config.RP_CHANNEL_IDS = orig_ids
        bot.config.PLOT_FILE = orig_plot
        bot._plots = orig_plots
        bot._channels.pop(cid, None)


def test_redaction():
    print("redaction")
    import bot

    secret = "sk-test-should-not-leak"
    shown = bot.player_failure_message("Helmsman Cole")
    check("dead air names the crew member", "Helmsman Cole" in shown and "dead air" in shown)
    check("failure line has no exception text", secret not in shown and "Traceback" not in shown)
    check("failure line is short", len(shown) < 160)
    leaked = "Traceback (most recent call last):\nRuntimeError: " + secret
    check("traceback is not spoken", bot.sanitize_spoken(leaked) is None)
    check("api error class is not spoken", bot.sanitize_spoken("APIConnectionError: refused") is None)
    aye = "Aye, sir. Steady as she goes."
    check("normal line is spoken", bot.sanitize_spoken(aye) == aye)
    gq = general_quarters_1mc("Bosun, sound general quarters.")
    check("1MC call is still spoken", bot.sanitize_spoken(gq) == gq)
    check("empty model line becomes a beat", bot.sanitize_spoken("  ") == "...")
    check("huge dump is not spoken", bot.sanitize_spoken("A" * 2000) is None)
    busy = bot.busy_line(3.2)
    check("cooldown line is generic", "4s" in busy and secret not in busy and "Error" not in busy)
    src = Path(bot.__file__).read_text(encoding="utf-8")
    check("channel no longer interpolates the exception", "are down:" not in src)
    chain = inspect.getsource(bot._run_crew_chain)
    check("crew chain is not a player turn", "from_player=False" in chain)
    handler = inspect.getsource(bot.on_message)
    check("player turn uses member authority", "member_may_order" in handler)
    check("player turn is marked from the player", "from_player=True" in handler)


def test_ship_gates():
    print("ship gates")
    import bot

    check("crew chain cannot mutate",
          bot.ship_mutation_policy("Lieutenant", from_player=False) == (False, False))
    check("officer player can mutate",
          bot.ship_mutation_policy("Lieutenant", from_player=True) == (True, True))
    check("seaman player can note but not steer",
          bot.ship_mutation_policy("Seaman", from_player=True) == (False, True))
    check("explicit officer role authority steers",
          bot.ship_mutation_policy("Seaman", from_player=True, allow_control=True) == (True, True))

    cid = 888002
    cs = bot.ChannelState(channel_id=cid, ship=ShipState(heading=90, speed=10, alert="normal", notes="kept"))
    orig_state = bot.config.STATE_FILE
    orig_plot = bot.config.PLOT_FILE
    orig_states = bot._ship_states
    orig_plots = bot._plots
    try:
        with tempfile.TemporaryDirectory() as tmp:
            bot.config.STATE_FILE = str(Path(tmp) / "ship.json")
            bot.config.PLOT_FILE = str(Path(tmp) / "plot.json")
            bot._ship_states = {}
            bot._plots = {}

            bot.apply_update(
                cs,
                {"heading": 10, "speed": 30, "alert": "general quarters",
                 "notes": "invented contact bearing 010"},
                "Lieutenant", allow_control=False, allow_notes=False,
                player_text="Bosun, get in here",
            )
            check("crew-chain heading unchanged", cs.ship.heading == 90)
            check("crew-chain speed unchanged", cs.ship.speed == 10)
            check("crew-chain alert unchanged", cs.ship.alert == "normal")
            check("crew-chain notes unchanged", cs.ship.notes == "kept")

            bot.apply_update(
                cs, {"notes": "reactor melting down bearing 999"}, "Seaman",
                player_text="Bosun, how's the deck?",
            )
            check("ungrounded seaman note dropped", cs.ship.notes == "kept")

            bot.apply_update(
                cs, {"heading": 180, "notes": "set course 180"}, "Seaman",
                player_text="set course 180",
            )
            check("seaman heading refused", cs.ship.heading == 90)
            check("control-language note refused", cs.ship.notes == "kept")

            bot.apply_update(
                cs, {"notes": "three friendlies, bearing 045"}, "Seaman",
                player_text="*three friendlies, bearing 045*",
            )
            check("grounded seaman note kept", "friendlies" in cs.ship.notes)
            check("seaman note did not write the plot", cs.plot.contacts == [])

            bot.apply_update(
                cs, {"speed": 999, "alert": "abandon ship", "heading": True}, "Lieutenant",
            )
            check("absurd speed refused", cs.ship.speed == 10)
            check("unknown alert refused", cs.ship.alert == "normal")
            check("bool heading refused", cs.ship.heading == 90)

            long_note = "bearing " + ("x" * 300)
            bot.apply_update(cs, {"notes": long_note}, "Lieutenant")
            check("overlong note refused", "xxx" not in cs.ship.notes)

            bot.apply_update(
                cs, {"heading": 270, "speed": 20, "alert": "GQ",
                     "notes": "friendly aircraft bearing 045\n<@99> @everyone `code`"},
                "Lieutenant",
            )
            check("officer heading applied", cs.ship.heading == 270)
            check("officer speed applied", cs.ship.speed == 20)
            check("gq alias applied", cs.ship.alert == "general quarters")
            check("note is one line", "\n" not in cs.ship.notes)
            check("mention stripped", "<@" not in cs.ship.notes and "@everyone" not in cs.ship.notes)
            check("backtick stripped", "`" not in cs.ship.notes)
            check("officer note kept the contact", "bearing 045" in cs.ship.notes)
            check("officer note wrote the plot", any(c.bearing == "045" for c in cs.plot.contacts))
    finally:
        bot.config.STATE_FILE = orig_state
        bot.config.PLOT_FILE = orig_plot
        bot._ship_states = orig_states
        bot._plots = orig_plots
        bot._ship_states.pop(cid, None)


def test_empty_followup_is_not_a_second_post():
    print("empty followup")
    import bot
    from npcs import CREW

    npc = next(n for n in CREW if n.key == "bosun")

    async def _run():
        sent = []

        async def fake_speak(cs, channel, npc, text):
            sent.append(text)
            return True

        orig = bot.speak
        bot.speak = fake_speak
        try:
            cs = bot.ChannelState(channel_id=888003, ship=ShipState())

            class Ch:
                pass

            posted = await bot._post_reply(
                cs, Ch(), npc,
                {"say": "Aye, sir.", "followup": ""},
                speaker_rank="Seaman",
                player_text="Bosun, report.",
                from_player=True,
                allow_control=False,
            )
            extra = [
                t for t in asyncio.all_tasks()
                if t is not asyncio.current_task() and not t.done()
            ]
            for task in extra:
                task.cancel()
            return posted, list(sent), extra
        finally:
            bot.speak = orig

    posted, sent, extra = asyncio.run(_run())
    check("ordinary reply is only the spoken line", posted == "Aye, sir." and sent == ["Aye, sir."])
    check("empty followup does not schedule a second post", extra == [])


def test_rate_limit():
    print("rate limit")
    import bot

    now = {"t": 1000.0}
    orig_user = bot.config.LLM_USER_COOLDOWN
    orig_chan = bot.config.LLM_CHANNEL_COOLDOWN
    orig_clock = bot.llm_limiter._clock
    bot.llm_limiter.reset()
    bot.llm_limiter._clock = lambda: now["t"]
    bot.config.LLM_USER_COOLDOWN = 10
    bot.config.LLM_CHANNEL_COOLDOWN = 4
    try:
        turn = {}
        check("first turn allowed", bot.take_llm_slot(1, 50, turn) == 0.0)
        now["t"] = 1009.0
        check("same message does not take a second slot", bot.take_llm_slot(1, 50, turn) == 0.0)
        check("new turn still inside the user window", 0 < bot.take_llm_slot(1, 50, {}) < 2)
        now["t"] = 1000.0
        bot.llm_limiter.reset()
        check("stamp", bot.take_llm_slot(1, 50, {}) == 0.0)
        now["t"] = 1003.0
        check("same user denied", bot.take_llm_slot(1, 50, {}) > 0)
        check("other user denied by the channel", bot.take_llm_slot(2, 50, {}) > 0)
        now["t"] = 1005.0
        check("channel gap lets the other user through", bot.take_llm_slot(2, 50, {}) == 0.0)
        check("first user still cooling on another channel", bot.take_llm_slot(1, 99, {}) > 0)
        now["t"] = 1010.0
        check("denial did not slide the first user's window", bot.take_llm_slot(1, 99, {}) == 0.0)
        bot.config.LLM_USER_COOLDOWN = 0
        bot.config.LLM_CHANNEL_COOLDOWN = 0
        bot.llm_limiter.reset()
        check("zero cooldown is open", bot.take_llm_slot(1, 50, {}) == 0.0)
        check("zero cooldown stays open", bot.take_llm_slot(1, 50, {}) == 0.0)
    finally:
        bot.config.LLM_USER_COOLDOWN = orig_user
        bot.config.LLM_CHANNEL_COOLDOWN = orig_chan
        bot.llm_limiter._clock = orig_clock
        bot.llm_limiter.reset()


def test_cloud_init_and_ignore():
    print("cloud-init and gitignore")
    mod = _cloud()
    src = (ROOT / "deploy" / "make_cloud_init.py").read_text(encoding="utf-8")
    check("generator does not read the project .env", 'ROOT / ".env"' not in src and "ROOT / '.env'" not in src)

    def boom(path):
        raise AssertionError(f"should not read {path}")

    check("default embeds nothing", mod.secrets_from_args(["prog"], read_text=boom) is None)
    check("--no-secrets wins and does not open the file",
          mod.secrets_from_args(
              ["prog", "--secrets-file", "deploy/secrets.env", "--no-secrets"],
              read_text=boom,
          ) is None)
    try:
        mod.secrets_from_args(["prog", "--secrets-file"])
        raise AssertionError("missing secrets path should fail")
    except SystemExit as exc:
        check("missing path is explained", "path" in str(exc).lower())

    plain, embedded = mod.resolve_runtime_env(None)
    check("default is not embedded", embedded is False)
    check("token placeholder", "PASTE_DISCORD_TOKEN_HERE" in plain)
    check("key placeholder", "PASTE_XAI_API_KEY_HERE" in plain)
    quiet = mod.render_script(plain, False, "QUFB")
    check("default script says to fill the env", "placeholders" in quiet)
    check("default script has no test token", "TEST_DISCORD_TOKEN" not in quiet)

    def reader(path):
        check("opt-in path is the file we named", path.name == "secrets.env")
        return "DISCORD_TOKEN=TEST_DISCORD_TOKEN\nXAI_API_KEY=TEST_XAI_KEY\nRP_CHANNEL_ID=42\n"

    got = mod.secrets_from_args(["prog", "--secrets-file", "deploy/secrets.env"], read_text=reader)
    env, embedded = mod.resolve_runtime_env(got)
    check("opt-in embeds", embedded is True)
    check("opt-in carries the test token", "TEST_DISCORD_TOKEN" in env and "TEST_XAI_KEY" in env)
    script = mod.render_script(env, True, "QUFB")
    check("opt-in script is marked", "embedded at generate time" in script)

    try:
        mod.resolve_runtime_env({"DISCORD_TOKEN": "line\nEVIL=1", "XAI_API_KEY": "TEST_XAI_KEY"})
        raise AssertionError("newline secret should be refused")
    except SystemExit as exc:
        check("newline refusal does not echo the value", "EVIL" not in str(exc))

    def ignored(path):
        return subprocess.run(
            ["git", "check-ignore", "-q", "--", path], cwd=ROOT,
        ).returncode == 0

    check(".env ignored", ignored(".env"))
    check(".env.local ignored", ignored(".env.local"))
    check(".env.example kept", not ignored(".env.example"))
    check("dist ignored", ignored("dist/HaylerBot"))
    check("build output ignored", ignored("build/HaylerBot.exe"))
    check("logs ignored", ignored("logs/bot.log"))
    check("state json ignored", ignored("ship_state.json"))
    check("secrets file ignored", ignored("deploy/secrets.env"))
    check("generated cloud-init ignored", ignored("deploy/oracle-cloud-init.sh"))
    tracked = subprocess.run(
        ["git", "ls-files", "--error-unmatch", "build/BUILD.md"],
        cwd=ROOT, capture_output=True, text=True,
    )
    check("build docs stay tracked", tracked.returncode == 0)


def main():
    test_channels_and_roles()
    test_redaction()
    test_ship_gates()
    test_empty_followup_is_not_a_second_post()
    test_rate_limit()
    test_cloud_init_and_ignore()
    print("all passed")


if __name__ == "__main__":
    main()
