# On a real iPhone

One-time setup:

1. **Xcode > Settings > Accounts**: add your Apple ID. A free account works ("Personal Team").
2. **iPhone**: connect it over USB and accept "Trust This Computer". Afterwards, Wi-Fi works too.
3. **Developer Mode**: Settings > Privacy & Security > Developer Mode (requires a restart).
4. **Auto-Lock**: Settings > Display & Brightness > Auto-Lock > **Never** while automating.
   A locked iPhone cannot be driven; the agent stops with a clear message.
5. **Face ID**: each time the runner starts, iOS asks for Face ID (or your code) to allow automation. Keep the iPhone
   unlocked and in hand, and accept.

`ghosthand start` checks steps 1 and 3 and says what is missing. By hand:

```bash
uv run ghosthand devices                          # the iPhone must be "reachable"
uv run ghosthand runner start -d "My iPhone"      # builds, signs, installs and starts the runner
```

On the very first launch, iOS refuses apps from an unknown developer: on the iPhone, go to **Settings > General >
VPN & Device Management > Apple Development: <your email> > Trust**, then start again.
The CLI prints these instructions when it detects the problem.

How it works:
- the runner is signed with your team (set `GHOSTHAND_TEAM` to force one) and bundle IDs unique to your account;
- with a free account, signing expires after **7 days**: the runner is rebuilt automatically after 6 days;
- the Mac reaches the runner through the CoreDevice tunnel that Xcode opens to the iPhone (USB or Wi-Fi). Its IPv6
  address is resolved once at startup, because each mDNS lookup of `<udid>.coredevice.local` takes several seconds;
- screenshots are downscaled to point size and JPEG-encoded on the iPhone: about 30 KB instead of 1.7 MB.
