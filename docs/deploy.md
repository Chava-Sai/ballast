# Deploying a free public demo

A live link is the strongest proof on a resume. The free path: **backend on Hugging Face Spaces (Docker)**,
**frontend on Vercel**.

## 1. Backend → Hugging Face Space
1. Create a Space: *SDK = Docker*, hardware *CPU basic (free)*.
2. In the Space settings add **secrets**:
   - `GROQ_API_KEY`: your Groq key (the demo also works without it, in simulated mode)
   - `BALLAST_CORS_ORIGINS`: `["https://<your-app>.vercel.app"]`
   - `BALLAST_ADMIN_TOKEN` (optional): set it to stop visitors from starting canaries or injecting chaos.
     Leave it unset if you *want* visitors to play with the chaos panel.
3. Push the repo to the Space with `deploy/huggingface/Dockerfile` as the root `Dockerfile`, and this
   front matter at the top of the Space's `README.md`:
   ```yaml
   ---
   title: Ballast
   sdk: docker
   app_port: 7860
   ---
   ```
4. Check `https://<user>-<space>.hf.space/readyz`.

`BALLAST_CHAT_RPM_PER_IP=12` (set in the image) keeps one visitor from draining your Groq quota; the
gateway's degradation ladder handles the rest. Spaces storage is ephemeral: SQLite and embedded Qdrant
rebuild from the seed corpus on restart, which is fine for a demo.

## 2. Frontend → Vercel
1. Import the repo, set **Root Directory** = `frontend`.
2. Environment variable `NEXT_PUBLIC_API_URL=https://<user>-<space>.hf.space`.
3. Deploy. (If you set `BALLAST_ADMIN_TOKEN`, do **not** put it in `NEXT_PUBLIC_ADMIN_TOKEN` on a public
   deployment: anything `NEXT_PUBLIC_*` ships to the browser.)

## 3. Keep it warm
Free Spaces sleep after inactivity. Before an interview, open the link once and run a few questions, or run
`scripts/simulate_traffic.py --base-url https://<space-url> --minutes 2 --rps 0.2` so the dashboards
have data.
