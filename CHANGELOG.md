# Changelog

## 1.1.0

- **Live learns your taste**: suggestions now learn from how you picked tracks in past sets, all on your computer. Blendbook replays your recent sets to check, and only uses what it learned if it finds more of your real next tracks. Insights shows how often it does.
- **Where to mix**: Live and Plan show when to bring the next track in, where to swap the bass and when the drop lands, from rekordbox's phrase analysis.
- **Rate your blends**: say which ones worked, on Live or in Sessions. Live and Plan favour those and drop the ones that didn't.
- **Practice**: a new page with up to five blends to drill from your recent sets. Your controller judges each try, or you do.
- **Venues**: add where you played to a set, and Plan spots tracks you've already played there.
- **Opens right away**: the page comes up while your library loads, instead of after it. Waveform energy is read once and remembered.
- **Update now**: Blendbook asks you once whether to check for new versions. If you say yes, a popup tells you when there's a newer Blendbook and takes you to the right download, or gives the commands if you run from source. It never opens during a set, "Later" keeps it away for a week, and a check that failed is tried again within minutes, not the next day.
- **Faster**: a 12-track plan builds about 7 times quicker, and new tracks in your history show up with far less work.
- **Fixed**: pressing "Bring it down" or "Lift it" while Live was updating was ignored for a few seconds, "Forgotten favourites" changed order between launches, and a slow first start could give up before opening the browser.
- **Fixed for long sets**: Listen no longer opens its own stream on your speaker, which could distort music over Bluetooth. Blendbook also stopped answering after enough time in a set, because it kept files open. Live listening could lose seconds when a save failed or overlapped, and pressing Start twice left a capture running.
- **Fixed**: a plan stopped short when its opener was also a locked track, switching sets quickly could show the wrong one, listening that heard nothing was shown as "level even", locking a track reset the plan's name, and a phone code typed in other characters crashed pairing.
- **Fixed**: changing two settings at once could fail or lose one, requests were dropped when many came at the same moment, and restarting right after quitting moved Blendbook to another port, where the browser had forgotten a learned controller. Online search showed only one result for titles in Cyrillic, Japanese and other scripts, and a slow search could replace a newer one. The built-in coach skipped tracks at exactly your tempo and failed on sets without BPMs, and a venue Wi-Fi's sign-in page crashed the Claude coach.
- **Fixed**: with Blendbook's window hidden behind rekordbox, a blend with both basses up could be logged as clean. A controller whose name Blendbook doesn't recognise couldn't be connected at all; now you can choose it. Recordings that failed because ffmpeg was missing are tried again once it's installed.
- **Safer Send to rekordbox**: if Blendbook can't tell whether rekordbox is open, it no longer writes to your library.

## 1.0.0

First public release.

- **Download and open**: a Mac app (.dmg) and a Windows installer, with Python and everything else built in.
- **Built for dance music and techno**, on rekordbox 6 and 7.
- **rekordbox first**: tempo and key come from rekordbox's own analysis, and energy from its waveforms for every analysed track, streamed ones included, with no internet. Online data only fills gaps.
- **Opens on Plan**, or on Live if a set is running. Plan builds a set from blends you've played before, and Plan and Insights lead with your taste: what you're leaning on, forgotten favourites, and what you've never played out.
- **Find new music**: similar artists from MusicBrainz and ListenBrainz, and songs and 30-second previews from Apple. Digs keep to your plan's sound, skip artists MusicBrainz places away from the club and household names far better known than anyone in your plan, give any one artist at most three tracks, take a minute or two the first time because Apple allows about 20 lookups a minute, and show their progress. Every track links to Apple Music, Spotify and Beatport.
- **Only rekordbox keys count**: harmonic picks and clash warnings don't use online keys, which matched rekordbox only 28% of the time. They're shown as estimates (≈8A), and the **Keys card** shows how many tracks still need analysing in rekordbox, and how.
- **Any controller**: the DDJ-FLX4 and DDJ-400 work right away; teach Blendbook any other MIDI controller in about a minute.
- **The built-in coach answers what you ask**, with no API key: what's next, lift it or bring it down, keys, tempo, time left, how the set's going, the last blend, how to get out of this track, and your plan.
- **Live keeps up** while hidden behind rekordbox, lets a hand-picked track give way to the next logged one, doesn't read a long outro as the set ending, and isn't held up by recording analysis.
- **Listen** measures levels. rekordbox doesn't allow recording streamed tracks, so Blendbook doesn't save audio from the page, but it analyses rekordbox's REC and dropped-in recordings.
- **Settings**: choose your rekordbox folder if it isn't in the usual place, copy diagnostics for bug reports, and turn on an optional daily check for new versions. A clear message if a rekordbox update stops Blendbook reading your library.
- **Quick with big libraries**: tested with 26,000 tracks and 1,500 sets, where Sessions and Insights open in under a third of a second and a 12-track plan builds in about 3 seconds.
- First-run guidance, and a menu bar / tray icon to reopen or quit.
- Your data lives in your own user folder, separate from the app, so updates can't touch it.
