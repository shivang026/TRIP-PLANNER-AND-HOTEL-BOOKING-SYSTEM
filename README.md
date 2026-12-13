# YAATRA — AI Trip Planner & Hotel Booking Demo

YAATRA is a Flask + SQLite travel-planning application with account registration/login, a multi-step trip planner, route discovery, transport comparisons, sample stays, destination activities, a trip review, and simulated booking confirmation.

## Run locally (Windows / VS Code)

1. Extract the project ZIP and open the `YAATRA_Traveller_Experience_Update` folder.
2. Open **Terminal → New Terminal**.
3. Create and activate a virtual environment:

   ```powershell
   py -m venv venv
   .\venv\Scripts\Activate.ps1
   ```

   If PowerShell blocks activation, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` and activate again.
4. Install dependencies:

   ```powershell
   python -m pip install -r requirements.txt
   ```
5. Copy `.env.example` to `.env` and set a long random `SECRET_KEY`. SMTP settings are optional.
6. Start the app:

   ```powershell
   python app.py
   ```
7. Open `http://127.0.0.1:5000` in your browser. Do not open `index.html` directly or use Live Server.

SQLite creates `database/yaatra.db` automatically on first launch. The database is excluded from the ZIP so each installation starts with a clean local database. Keep `.env`, `database/`, and `venv/` private; they are ignored by Git.

## What is included

- Responsive travel-themed home, Explore, trip planner, review and confirmation screens.
- Profile workspace containing saved trips, booking history, favourite destinations and settings. My Trips is no longer a main-navigation item.
- Explore and attraction photography is resolved against the matching destination or landmark Wikipedia article on demand. Cards use a neutral placeholder when no matching article thumbnail is available; unrelated stock photos are not substituted.
- Route discovery using OpenStreetMap Nominatim and OSRM, with request timeouts and clearer failure messages.
- Estimated transport comparison for train, bus, flight, personal car and cab. Flight estimates require air service at both endpoints and a route of at least 120 km; train estimates are modelled below comparable bus fares.
- Preference-based destination activity suggestions for supported destinations, with general fallback recommendations elsewhere.
- Sample destination-specific stay catalogues with room, bathroom, balcony, view, amenities, image and indicative nightly-price details.
- Redesigned trip review with itinerary, selections, a full estimated cost breakdown, per-traveller and daily estimates, budget utilisation, and a planning-readiness assessment.
- Idempotent trip saving: repeated confirmation clicks/retries with the same request key reuse the original saved trip.
- Preference/category-specific activity photography with distinct photos for each suggested attraction, plus a redesigned printable booking confirmation receipt.
- Editable booking-confirmation email field; any syntactically valid recipient address can be entered, and delivery uses that address when SMTP is configured.
- UPI and card demo forms with client-side validation. Payment inputs are not sent to the backend and are not stored. Use fictional test details only; never enter real payment credentials.
- SQLite-backed user, trip and booking records. Passwords are stored as hashes.
- Optional SMTP welcome and booking confirmation emails, with STARTTLS / implicit TLS support and safe diagnostic logging.
- Faster destination autocomplete, lazy-loaded destination photos, cached geocoding/route lookups, fastest-route-first recommendations, stale-response protection and shorter timeouts for slow external route requests.

## SMTP email setup (optional)

The app loads `.env` from the project directory, independent of the terminal's current working directory. For Gmail, use a Google App Password rather than your normal account password.

Example for STARTTLS (recommended for port 587):

```env
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=your-sender@gmail.com
SMTP_PASSWORD=your-app-password
SMTP_FROM=YAATRA <your-sender@gmail.com>
SMTP_USE_SSL=false
SMTP_USE_STARTTLS=true
```

For implicit TLS, use port `465` and set `SMTP_USE_SSL=true`. Restart Flask after changing `.env`. The `/api/health` response reports only whether the required SMTP settings are present; it never returns credentials. SMTP errors are logged with the host, port and error type only; credentials and message contents are not logged.

If email still fails, verify the SMTP host, port, sender address, account username, App Password, provider security requirements, and whether outbound SMTP is permitted by your network. Check the recipient's spam folder. Email delivery cannot be verified without a live SMTP connection and valid credentials.

## Important demo limitations

- Hotels, properties, images, ratings, nightly prices, attraction distances, transport fares and durations are illustrative sample data, not live inventory, provider quotes, confirmed reservations or verified property details.
- Destination activities are curated rule-based sample recommendations for selected destinations, with a generic fallback elsewhere; no external AI/LLM service is connected. Check current opening times, local access, weather and safety information before travel.
- OpenStreetMap geocoding and OSRM route calculations require internet access and may be rate-limited or unavailable. The UI uses timeouts rather than waiting indefinitely.
- Demo UPI/card selections do not move money. Never enter real card numbers, CVV, UPI IDs or PINs.
- Email delivery requires SMTP settings and network access. It is optional; registration and booking still work if email is unavailable.
- Set `SESSION_COOKIE_SECURE=true` when serving the site over HTTPS. Keep `FLASK_DEBUG=false` outside local development.

## Project structure

- `app.py` — Flask routes, SQLite setup, sample data, SMTP and demo booking logic
- `templates/index.html` — website layout and planner steps
- `static/style.css` — responsive visual system
- `static/script.js` — planner, route, transport, stay, payment and profile interactions
- `static/*-destination.svg` — local destination artwork and image fallbacks
- `tests/` — offline Flask smoke tests

## Run tests

```powershell
python -m unittest discover -s tests -v
```


## Image and route behaviour

Destination and attraction photos are fetched from the matching Wikipedia article thumbnail where one is available. If no exact article thumbnail is found, YAATRA keeps a neutral placeholder rather than displaying an unrelated photograph. Route distances and durations are provided by OpenStreetMap/OSRM and should be checked against current road conditions before departure.
