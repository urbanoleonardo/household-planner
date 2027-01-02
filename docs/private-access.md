# Private access from other devices

[Tailscale Serve](https://tailscale.com/kb/1312/serve) lets you open Household Planner from
your phone or another device of your own. The app keeps running on your computer and keeps
listening only on `127.0.0.1`. Tailscale forwards requests to it from devices on your private
Tailscale network, called a tailnet.

## Before you start

- **The app has no sign-in.** Anyone who can reach the Serve address through Tailscale
  can read and change your household data. By default that includes every user and device on
  your tailnet, and anyone you have shared the computer with. If others use your tailnet,
  limit access with [Tailscale access controls](https://tailscale.com/kb/1018/acls) first.
- **Never use `tailscale funnel`.** Funnel publishes the app on the public internet. To rule it
  out, leave the `funnel` node attribute out of your tailnet policy file. See
  [Tailscale Funnel](https://tailscale.com/kb/1223/funnel).
- **The computer's name becomes public.** Serve uses an
  [HTTPS certificate](https://tailscale.com/kb/1153/enabling-https), and the full name in that
  certificate is recorded in a public log. Rename the computer in the Tailscale admin console
  first if its name is personal. The app itself stays private.

## Set up

1. [Install Tailscale](https://tailscale.com/download) 1.52 or later on your computer and your
   phone, and sign in to the same tailnet on both.
2. On the computer, start the app. Add your config folder to use your own data:

   ```bash
   ./scripts/run-app.sh ~/household-planner-data --no-browser
   ```

3. In a second terminal on the computer, check for earlier Tailscale sharing:

   ```bash
   tailscale serve status
   ```

   `No serve config` means nothing is shared. If any entry says `Funnel on`, turn that Funnel
   off before you continue.

4. Start Serve in the same terminal. On Linux, you may need `sudo`:

   ```bash
   tailscale serve http://127.0.0.1:8080
   ```

   The first time, Tailscale may show a link to enable HTTPS for your tailnet. Open it and
   approve. If the command says a listener already exists for port 443, another Serve
   setup uses that port. Remove it, or add `--https=8443` and include `:8443` in the address.

5. Check that the output includes `Available within your tailnet:` and shows an address
   like `https://computer.example.ts.net`. If it says `Available on the internet:`, press
   Ctrl+C at once.

6. Open that address in your phone's browser. The first load can take a little longer while
   Tailscale gets the certificate.

If you start the app with `--port`, use the same port in the `tailscale serve` command.

## Use it

- The computer must stay on and awake, with the app and `tailscale serve` running and
  Tailscale connected on both devices.
- Every device shares one workspace, and one tab is active at a time. Opening the app on your
  phone takes over from the computer. Choose **Use here** on the other device to switch back.
  A tab that reconnects after losing its connection can also take over.
- Edits and results stay while the app runs. Saved sets are stored on the computer, and
  exports download to the device you are using.

## Stop

Press Ctrl+C in the terminal running `tailscale serve`. Access from other devices ends, and
the app keeps running on `http://127.0.0.1:8080` until you stop it too.

## If it does not load

- Check that both devices show as connected in Tailscale and that the app opens at
  `http://127.0.0.1:8080` on the computer.
- Use the full `https://` address that `tailscale serve` printed.
- If your shell cannot find `tailscale` on a Mac, see the
  [Tailscale CLI instructions](https://tailscale.com/kb/1080/cli).
