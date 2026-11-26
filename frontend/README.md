# Mediahouse website

React, TypeScript, Vite, Tailwind and shadcn/ui. Default theme only.

Run `npm ci --prefix frontend`, `npm run build --prefix frontend` and `npm run lint --prefix frontend` from the repository root. Build the clean Python wheel with `python tools/build_web_release.py --outdir dist` in the Linux project venv.

The compiled site is packaged into the native server. No API keys or private endpoints belong in the client. Use the server’s same-origin URL for authenticated browser checks. Read [the web-client guide](../docs/web-client.md) for pages, security, playback and limits.
