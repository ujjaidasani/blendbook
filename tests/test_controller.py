"""The controller listener (web/js/midi.js), run in Node with a clock the test controls."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

MIDI_JS = Path(__file__).resolve().parent.parent / "web" / "js" / "midi.js"

# Timers never fire: a window hidden behind rekordbox may only get one a minute, and MIDI still arrives
SETUP = """
globalThis.localStorage = { getItem: () => null, setItem() {} };
let now = 1e12;
Date.now = () => now;
globalThis.setInterval = () => 1;
globalThis.clearInterval = () => {};
const { createFlx4Monitor } = await import(URL);
const events = [];
const mon = createFlx4Monitor({ onEvent: (e) => events.push(e) });
const turn = (deck, cc, v) => { mon.feed(0xB0 + deck, cc, v); mon.feed(0xB0 + deck, cc + 32, v); };
const LOW = 0x0F, FADER = 0x13;
const wait = (sec) => { now += sec * 1000; };
turn(0, LOW, 127); turn(0, FADER, 127); turn(1, FADER, 0);
mon.feed(0x90, 0x0B, 127); mon.feed(0x91, 0x0B, 127);
"""


@unittest.skipUnless(shutil.which("node"), "needs Node")
class HiddenWindow(unittest.TestCase):
    def blend(self, moves: str) -> dict:
        js = SETUP.replace("URL", json.dumps(MIDI_JS.as_uri())) + moves + """
        console.log(JSON.stringify(events.find((e) => e.type === "transition_end")));
        process.exit(0);"""
        out = subprocess.run(["node", "--input-type=module", "-e", js], capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_basses_up_together_are_counted_with_no_timers(self):
        got = self.blend("turn(1, LOW, 127); turn(1, FADER, 127); wait(12); turn(0, LOW, 0); wait(8); turn(0, FADER, 0);")
        self.assertEqual((got["durationSec"], got["bassOverlapSec"]), (20, 12))
        self.assertIn("Both basses up for 12s", got["verdict"])

    def test_a_clean_swap_stays_clean(self):
        got = self.blend("turn(1, LOW, 0); turn(1, FADER, 127); wait(16); turn(0, LOW, 0); turn(1, LOW, 127); wait(8); turn(0, FADER, 0);")
        self.assertEqual(got["bassOverlapSec"], 0)
        self.assertEqual(got["verdict"], "Clean 24s blend, bass swapped")


if __name__ == "__main__":
    unittest.main()
