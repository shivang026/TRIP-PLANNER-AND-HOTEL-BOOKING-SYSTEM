
import os
import sqlite3
import secrets
import string
import json
import smtplib
import ssl
import logging
import re
import urllib.request
import urllib.parse
from email.message import EmailMessage
from datetime import datetime
from functools import wraps

from flask import Flask, request, jsonify, render_template, session
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash, check_password_hash

# Load the project's .env regardless of the shell's current working directory.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"), override=False)

# --------------------------------------------------
# 1. CONFIGURATION
# --------------------------------------------------

DATABASE_PATH = os.getenv("DATABASE_PATH", "database/yaatra.db")

if not os.path.isabs(DATABASE_PATH):
    DATABASE_PATH = os.path.join(BASE_DIR, DATABASE_PATH)

os.makedirs(os.path.dirname(DATABASE_PATH), exist_ok=True)

app = Flask(__name__, template_folder="templates", static_folder="static")

app.config["SECRET_KEY"] = os.getenv("SECRET_KEY") or "development-only-change-me"
if app.config["SECRET_KEY"] == "development-only-change-me":
    logging.getLogger("yaatra").warning("SECRET_KEY is not configured; set a private value in .env before deployment.")

app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["PERMANENT_SESSION_LIFETIME"] = 86400

app.config["JSON_SORT_KEYS"] = False
app.config["SESSION_COOKIE_SECURE"] = os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true"


# --------------------------------------------------
# 2. DATABASE CONNECTION
# --------------------------------------------------

def get_db():
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


def init_db():
    db = get_db()
    db.execute("PRAGMA journal_mode = WAL")

    db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            phone TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS trips (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            origin TEXT NOT NULL,
            destination TEXT NOT NULL,
            start_date TEXT,
            end_date TEXT,
            travellers INTEGER DEFAULT 1,
            budget REAL DEFAULT 0,
            transport TEXT DEFAULT 'skip',
            hotel_id INTEGER,
            expenses TEXT,
            itinerary TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
                ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS hotels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            destination TEXT NOT NULL,
            description TEXT,
            image_url TEXT,
            price_per_night REAL NOT NULL,
            rating REAL DEFAULT 4.0,
            room_type TEXT,
            amenities TEXT,
            category TEXT DEFAULT 'Hotel'
        );

        CREATE TABLE IF NOT EXISTS trip_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            request_key TEXT NOT NULL,
            trip_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(user_id, request_key),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY(trip_id) REFERENCES trips(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            booking_ref TEXT UNIQUE NOT NULL,
            user_id INTEGER NOT NULL,
            trip_id INTEGER NOT NULL,
            hotel_id INTEGER,
            status TEXT DEFAULT 'Confirmed',
            total_amount REAL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id),
            FOREIGN KEY(trip_id) REFERENCES trips(id),
            FOREIGN KEY(hotel_id) REFERENCES hotels(id)
        );
    """)

    hotel_count = db.execute(
        "SELECT COUNT(*) FROM hotels"
    ).fetchone()[0]

    if hotel_count == 0:
        sample_hotels = [
            (
                "Mountain View Retreat",
                "Manali",
                "A comfortable mountain stay with scenic views.",
                "https://images.unsplash.com/photo-1542314831-068cd1dbfeeb",
                2500, 4.5, "Deluxe Room",
                "WiFi,Parking,Restaurant,Balcony", "Hotel"
            ),
            (
                "Himalayan Homestay",
                "Manali",
                "A peaceful homestay surrounded by mountains.",
                "https://images.unsplash.com/photo-1445019980597-93fa8acb246c",
                1800, 4.4, "Mountain View Room",
                "WiFi,Parking,Mountain View,Kitchen", "Homestay"
            ),
            (
                "Royal Heritage Stay",
                "Jaipur",
                "Traditional style accommodation in Jaipur.",
                "https://images.unsplash.com/photo-1566073771259-6a8506099945",
                3000, 4.6, "Premium Room",
                "WiFi,Pool,Restaurant,AC", "Hotel"
            ),
            (
                "Beachside Escape",
                "Goa",
                "A relaxing stay close to the beach.",
                "https://images.unsplash.com/photo-1571896349842-33c89424de2d",
                3500, 4.7, "Sea View Room",
                "WiFi,Pool,Beach Access,Restaurant", "Hotel"
            ),
            (
                "Riverside Nature Stay",
                "Rishikesh",
                "A peaceful stay near the river and nature.",
                "https://images.unsplash.com/photo-1449158743715-0a90ebb6d2d8",
                2000, 4.3, "Standard Room",
                "WiFi,Restaurant,Garden,Parking", "Homestay"
            )
        ]

        db.executemany("""
            INSERT INTO hotels (
                name, destination, description, image_url,
                price_per_night, rating, room_type,
                amenities, category
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, sample_hotels)

    # Additive hotel-detail columns keep existing databases compatible.
    existing = {row[1] for row in db.execute("PRAGMA table_info(hotels)").fetchall()}
    for column, definition in {
        "bathroom": "TEXT DEFAULT 'Private attached washroom'",
        "balcony": "TEXT DEFAULT 'Subject to room selection'",
        "view_type": "TEXT DEFAULT 'City / local view'",
        "room_count": "INTEGER DEFAULT 1",
        "gallery_json": "TEXT DEFAULT '[]'"
    }.items():
        if column not in existing:
            db.execute(f"ALTER TABLE hotels ADD COLUMN {column} {definition}")
    # Additive booking payment field for existing databases.
    booking_columns = {row[1] for row in db.execute("PRAGMA table_info(bookings)").fetchall()}
    if "payment_mode" not in booking_columns:
        db.execute("ALTER TABLE bookings ADD COLUMN payment_mode TEXT DEFAULT 'Cash on Arrival'")
    db.commit()
    db.close()


# --------------------------------------------------
# 3. HELPER FUNCTIONS
# --------------------------------------------------

def response(message, status=200, **data):
    return jsonify({
        "success": status < 400,
        "message": message,
        **data
    }), status


def login_required(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return response("Please login first.", 401)
        return function(*args, **kwargs)
    return wrapper


def current_date():
    return datetime.now().isoformat(timespec="seconds")


def make_booking_reference():
    letters = string.ascii_uppercase + string.digits
    return "YAATRA-" + "".join(
        secrets.choice(letters) for _ in range(8)
    )


def valid_email(email):
    if not isinstance(email, str) or len(email) > 254:
        return False
    return bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email.strip()))


DESTINATIONS = sorted(set([
    "Agra", "Ahmedabad", "Aizawl", "Ajmer", "Amritsar", "Aurangabad", "Bengaluru", "Bhopal", "Bhubaneswar", "Bikaner", "Chandigarh", "Chennai", "Coimbatore", "Cuttack", "Darjeeling", "Dehradun", "Delhi", "Dharamshala", "Diu", "Gangtok", "Gandhinagar", "Gaya", "Goa", "Gokarna", "Gulmarg", "Gurugram", "Guwahati", "Gwalior", "Hampi", "Haridwar", "Hyderabad", "Imphal", "Indore", "Jabalpur", "Jaipur", "Jaisalmer", "Jalandhar", "Jammu", "Jodhpur", "Kanchipuram", "Kanpur", "Kanyakumari", "Kochi", "Kodaikanal", "Kolkata", "Kozhikode", "Kullu", "Leh", "Lonavala", "Lucknow", "Madurai", "Manali", "Mangalore", "Mumbai", "Munnar", "Mussoorie", "Mysuru", "Nainital", "Nagpur", "Nashik", "Ooty", "Panaji", "Patna", "Pondicherry", "Pune", "Puri", "Pushkar", "Ranchi", "Rishikesh", "Shillong", "Shimla", "Siliguri", "Srinagar", "Surat", "Thanjavur", "Thiruvananthapuram", "Udaipur", "Ujjain", "Vadodara", "Varanasi", "Vijayawada", "Visakhapatnam", "Wayanad", "Yercaud"
]))


def send_email(to_address, subject, body):
    """Send optional transactional email; never log credentials or message contents."""
    host = (os.getenv("SMTP_HOST") or "").strip()
    username = (os.getenv("SMTP_USER") or "").strip()
    password = os.getenv("SMTP_PASSWORD") or ""
    sender = (os.getenv("SMTP_FROM") or username).strip()
    recipient = (to_address or "").strip()
    if not all([host, username, password, sender, recipient]):
        app.logger.info("SMTP not configured; skipping email delivery.")
        return False

    try:
        port = int(os.getenv("SMTP_PORT", "587"))
    except ValueError:
        app.logger.error("SMTP_PORT must be a valid integer.")
        return False

    use_ssl = os.getenv("SMTP_USE_SSL", "").strip().lower() in {"1", "true", "yes"} or port == 465
    use_starttls = os.getenv("SMTP_USE_STARTTLS", "true").strip().lower() in {"1", "true", "yes"}
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = recipient
    message.set_content(body)

    try:
        if use_ssl:
            with smtplib.SMTP_SSL(host, port, timeout=15, context=ssl.create_default_context()) as server:
                server.login(username, password)
                server.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=15) as server:
                server.ehlo()
                if use_starttls:
                    server.starttls(context=ssl.create_default_context())
                    server.ehlo()
                server.login(username, password)
                server.send_message(message)
        app.logger.info("SMTP delivery succeeded (host=%s, port=%s).", host, port)
        return True
    except (smtplib.SMTPException, OSError, ssl.SSLError) as exc:
        # Exception text can contain server diagnostics; do not print env values or credentials.
        app.logger.error("SMTP delivery failed (host=%s, port=%s, error_type=%s).", host, port, type(exc).__name__)
        app.logger.debug("SMTP diagnostic", exc_info=True)
        return False


def ensure_destination_hotels(destination):
    """Ensure each destination has 30 uniquely named sample stays and distinct photos."""
    db = get_db()
    existing = db.execute(
        "SELECT id, name FROM hotels WHERE LOWER(destination)=LOWER(?) ORDER BY id",
        (destination,)
    ).fetchall()
    styles = [
        "Pine Ridge Retreat", "Cloudview Residency", "The Cedar House",
        "Summit View Lodge", "Riverstone Suites", "Wildflower Homestay",
        "The Fern Escape", "Valley Nest", "Heritage Courtyard", "Bluebird Inn",
        "Mountain Hearth", "Lakeside Haven", "The Traveller's Rest",
        "Orchard Boutique Stay", "Sunrise View Hotel", "The Alpine Rooms",
        "Maple Leaf Residency", "Serenity Guest House", "The Vista Hotel",
        "Meadowbrook Stay", "The Roamers Lodge", "Silver Oak Retreat",
        "Hilltop Hideaway", "The Local House", "Evergreen Suites",
        "The Scenic Stop", "Juniper Boutique Hotel", "Wanderlust Residency",
        "The Quiet Corner", "Horizon Homestay"
    ]
    destination_key = destination.lower()
    if destination_key in {"agra", "jaipur", "hampi", "varanasi", "udaipur", "delhi"}:
        styles = ["Heritage Courtyard", "Old City Residency", "The Haveli House", "Palace View Stay", "Craftsman Suites", "Garden Heritage Inn"] * 5
        stay_description = "An illustrative heritage-area stay with locally inspired interiors and a comfortable base for sightseeing."
        view_choices = ["Old town view", "Courtyard view", "Garden view", "City view"]
    elif destination_key in {"goa", "kochi", "mumbai", "gokarna", "diu", "pondicherry"}:
        styles = ["Coastal Breeze Stay", "Seaside Rooms", "Palm Grove Retreat", "Harbour House", "The Shoreline Inn", "Sunset Suites"] * 5
        stay_description = "An illustrative coastal stay concept with relaxed interiors and easy access to local neighbourhoods."
        view_choices = ["Garden view", "Coastal-style view", "Courtyard view", "City view"]
    else:
        stay_description = f"An illustrative {destination} accommodation with a comfortable base for local sightseeing."
        view_choices = ["Mountain view", "Garden view", "Valley view", "City view"]
    photos = [
        "photo-1566073771259-6a8506099945",
        "photo-1542314831-068cd1dbfeeb",
        "photo-1445019980597-93fa8acb246c",
        "photo-1571896349842-33c89424de2d",
        "photo-1449158743715-0a90ebb6d2d8",
        "photo-1520250497591-112f2f40a3f4",
        "photo-1564013799919-ab600027ffc6",
        "photo-1511818966892-d7d671e672a2",
        "photo-1582719508461-905c673771fd",
        "photo-1590490360182-c33d57733427",
        "photo-1611892440504-42a792e24d32",
        "photo-1618221195710-dd6b41faaea6",
        "photo-1601918774946-25832a4be0d6",
        "photo-1600210492486-724fe5c67fb0",
        "photo-1600566753086-00f18fb6b3ea",
        "photo-1600607687920-4e2a09cf159d",
        "photo-1600607687644-c7171b42498f",
        "photo-1600566753190-17f0baa2a6c3",
        "photo-1600607687939-ce8a6c25118c",
        "photo-1564501049412-61c2a3083791",
        "photo-1578683010236-d716f9a3f461",
        "photo-1596394516093-501ba68a0ba6",
        "photo-1563911302283-d2bc129e7570",
        "photo-1540518614846-7eded433c457",
        "photo-1568084680786-a84f91d1153c",
        "photo-1584132967334-10e028bd69f7",
        "photo-1595576508898-0ad5c879a061",
        "photo-1566665797739-1674de7a421a",
        "photo-1560200353-ce0a76b1d438",
        "photo-1596436889106-be35e843f974"
    ]
    amenities = [
        "WiFi,Restaurant,Parking", "WiFi,Pool,AC", "WiFi,Balcony,Mountain View",
        "WiFi,Kitchen,Garden", "WiFi,Restaurant,Room Service"
    ]
    for i in range(len(existing), 30):
        name = f"{destination} {styles[i]}"
        price = [950, 1250, 1550, 1850, 2200, 2600, 3100, 3600, 4200, 4900][i % 10]
        db.execute("""INSERT INTO hotels
            (name,destination,description,image_url,price_per_night,rating,room_type,
             amenities,category,bathroom,balcony,view_type,room_count,gallery_json)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (name, destination,
             stay_description,
             f"https://images.unsplash.com/{photos[i]}?auto=format&fit=crop&w=1000&q=85",
             price, round(4.0+(i%9)*0.1,1),
             ["Standard Room","Deluxe Room","Family Room","View Room"][i%4],
             amenities[i%len(amenities)], ["Hotel","Homestay","Guest House"][i%3],
             "Private attached washroom", ["Private balcony","Shared balcony","No balcony"][i%3],
             view_choices[i%len(view_choices)], 1, "[]"))
    # Repair legacy/demo rows too: each listing receives a different image.
    rows = db.execute("SELECT id, gallery_json FROM hotels WHERE LOWER(destination)=LOWER(?) ORDER BY id", (destination,)).fetchall()
    for index, row in enumerate(rows):
        if row["gallery_json"] and row["gallery_json"] != "[]":
            continue
        gallery = [f"https://images.unsplash.com/{photos[(index + offset) % len(photos)]}?auto=format&fit=crop&w=900&q=80" for offset in (0, 7, 14)]
        db.execute("UPDATE hotels SET image_url=?, gallery_json=? WHERE id=?",
                   (gallery[0], json.dumps(gallery), row["id"]))
    db.commit()
    db.close()

# Wikimedia page thumbnails keep attraction photos tied to the actual landmark.
_WIKI_IMAGE_CACHE = {}
def wikipedia_thumbnail(title):
    if not title:
        return None
    key = str(title).strip()
    if key in _WIKI_IMAGE_CACHE:
        return _WIKI_IMAGE_CACHE[key]
    image = None
    try:
        url = "https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(key.replace(" ", "_"), safe="()_,-")
        req = urllib.request.Request(url, headers={"User-Agent": "YAATRA-Student-Travel-Planner/1.0 (landmark image lookup)"})
        with urllib.request.urlopen(req, timeout=3.5) as result:
            payload = json.loads(result.read().decode("utf-8"))
            image = (payload.get("thumbnail") or {}).get("source")
    except Exception:
        image = None
    _WIKI_IMAGE_CACHE[key] = image
    return image


ACTIVITY_CATALOG = {
    "agra": {
        "Family": [("Taj Mahal", "Heritage landmark", "Explore the marble mausoleum and gardens; allow time for security and entry queues.", "Agra, Uttar Pradesh", 0), ("Agra Fort", "History", "Discover Mughal-era courtyards, halls and views towards the Taj.", "Agra, Uttar Pradesh", 3), ("Mehtab Bagh", "Garden", "Enjoy a peaceful riverside garden viewpoint across the Yamuna.", "Agra, Uttar Pradesh", 5)],
        "Cultural": [("Taj Mahal", "UNESCO heritage", "A landmark of Mughal architecture and craftsmanship.", "Agra, Uttar Pradesh", 0), ("Agra Fort", "Fort", "A historic red sandstone fort with palaces and courtyards.", "Agra, Uttar Pradesh", 3), ("Akbar's Tomb", "Monument", "Visit the monumental tomb complex at Sikandra.", "Sikandra, Agra", 10)],
        "Romantic": [("Mehtab Bagh", "Sunset viewpoint", "A garden setting with a classic Taj Mahal view.", "Agra, Uttar Pradesh", 5), ("Taj Mahal gardens", "Scenic walk", "Take a relaxed walk through the landscaped complex.", "Agra, Uttar Pradesh", 0)],
        "Nature": [("Mehtab Bagh", "Garden", "A quiet green space overlooking the Yamuna and Taj Mahal.", "Agra, Uttar Pradesh", 5), ("Keetham Lake", "Birding and nature", "A wetland and birdwatching area outside the city.", "Sur Sarovar, Agra", 20)]
    },
    "hampi": {
        "Cultural": [("Virupaksha Temple", "Temple", "Explore one of Hampi's best-known active temple complexes.", "Hampi Bazaar, Karnataka", 0), ("Vittala Temple", "Heritage", "See the celebrated stone chariot and carved mandapas.", "Hampi, Karnataka", 3), ("Hemakuta Hill", "Heritage viewpoint", "Walk among temple ruins and broad landscape views.", "Hampi, Karnataka", 2)],
        "Adventure": [("Matanga Hill", "Hike", "A steep rocky climb with panoramic views; go with suitable footwear and daylight.", "Hampi, Karnataka", 2), ("Anjanadri Hill", "Hill walk", "Climb the steps for views across the Tungabhadra landscape.", "Anegundi, Karnataka", 5), ("Tungabhadra riverside", "Nature walk", "Enjoy a relaxed riverside walk in permitted public areas.", "Hampi, Karnataka", 1)],
        "Nature": [("Tungabhadra riverside", "River landscape", "Explore the boulder-strewn river landscape from designated public paths.", "Hampi, Karnataka", 1), ("Sanapur Lake", "Lake", "Enjoy the rocky lakeside scenery; check local access and water-safety rules.", "Sanapur, Karnataka", 6), ("Hemakuta Hill", "Scenic viewpoint", "See the rocky landscape and temple silhouettes.", "Hampi, Karnataka", 2)]
    },
    "jaipur": {
        "Cultural": [("Amber Fort", "Fort", "Explore the hilltop palace complex and courtyards.", "Amer, Jaipur", 11), ("City Palace", "Museum and palace", "Discover royal collections and historic courtyards.", "Pink City, Jaipur", 0), ("Jantar Mantar", "UNESCO heritage", "See the historic astronomical instruments.", "Pink City, Jaipur", 1), ("Hawa Mahal", "Monument", "View Jaipur's iconic honeycomb façade.", "Badi Choupad, Jaipur", 1)],
        "Family": [("Albert Hall Museum", "Museum", "A varied museum collection in a landmark building.", "Ram Niwas Garden, Jaipur", 3), ("Jaipur Zoo and gardens", "Family outing", "A relaxed outing around the Ram Niwas Garden area.", "Jaipur, Rajasthan", 3), ("Jal Mahal viewpoint", "Lake view", "Enjoy the palace view from the public lakeside promenade.", "Amer Road, Jaipur", 5)]
    },
    "manali": {
        "Adventure": [("Solang Valley", "Outdoor activities", "A mountain valley for seasonal guided outdoor activities; check operators and weather.", "Solang, Himachal Pradesh", 14), ("Atal Tunnel viewpoint areas", "Mountain scenery", "Explore designated viewpoints and visitor areas subject to road and weather conditions.", "Manali region", 25), ("Jogini Falls trail", "Nature walk", "A popular walk to a waterfall; check trail conditions locally.", "Vashisht, Manali", 4)],
        "Nature": [("Jogini Falls", "Waterfall", "A scenic waterfall reached by a local walking trail.", "Vashisht, Manali", 4), ("Van Vihar", "Pine forest park", "A calm cedar and pine woodland walk.", "Mall Road, Manali", 1), ("Old Manali riverside", "Scenic walk", "Explore the village lanes and riverside setting.", "Old Manali", 2)]
    },
    "rishikesh": {
        "Adventure": [("Shivpuri", "River activities", "Find licensed rafting operators and check seasonal river conditions.", "Shivpuri, Uttarakhand", 16), ("Neer Garh Waterfall", "Waterfall trail", "A forest-side walk to a waterfall; use marked paths.", "Rishikesh, Uttarakhand", 5)],
        "Nature": [("Neer Garh Waterfall", "Waterfall", "A scenic waterfall and walking trail near Rishikesh.", "Rishikesh, Uttarakhand", 5), ("Vashishta Gufa", "Quiet nature spot", "A peaceful riverside cave area surrounded by greenery.", "Shivpuri area", 25), ("Rajaji National Park", "Wildlife and nature", "Explore permitted visitor areas and guided experiences.", "Uttarakhand", 20)]
    },
    "goa": {
        "Family": [("Basilica of Bom Jesus", "Heritage", "Visit the historic church complex in Old Goa.", "Old Goa", 10), ("Dona Paula viewpoint", "Scenic viewpoint", "Enjoy coastal views from the public viewpoint.", "Panaji, Goa", 7), ("Miramar Beach", "Beach", "A convenient beach walk near Panaji.", "Panaji, Goa", 4)],
        "Romantic": [("Chapora Fort", "Coastal viewpoint", "Enjoy broad views over the coastline from the fort area.", "Vagator, Goa", 20), ("Cabo de Rama", "Cliffside heritage", "Explore the fort grounds and coastal scenery.", "South Goa", 55), ("Palolem Beach", "Beach", "A scenic beach for a relaxed day by the sea.", "Canacona, Goa", 65)],
        "Nature": [("Dudhsagar Falls", "Waterfall", "A major waterfall; access depends on season and authorised transport.", "Sanguem, Goa", 60), ("Salim Ali Bird Sanctuary", "Birding", "Explore mangrove habitat by authorised boat or visitor route.", "Chorao Island, Goa", 12)]
    },
    "varanasi": {"Cultural": [("Dashashwamedh Ghat", "Riverfront heritage", "Explore the historic riverfront and public ghats.", "Varanasi, Uttar Pradesh", 0), ("Kashi Vishwanath Temple", "Temple", "Visit the major Shiva temple; check current entry arrangements.", "Varanasi, Uttar Pradesh", 1), ("Sarnath", "Buddhist heritage", "Explore the archaeological and museum area.", "Sarnath, Varanasi", 10)]},
    "shimla": {"Nature": [("The Ridge", "Scenic walk", "Walk the central open promenade with views towards the surrounding hills.", "Shimla, Himachal Pradesh", 0), ("Jakhu Temple", "Temple and viewpoint", "Visit Shimla’s hilltop Hanuman temple; check local access and walking conditions.", "Jakhu Hill, Shimla", 2), ("Kufri", "Mountain outing", "Enjoy a hill outing; check weather and seasonal access.", "Kufri, Himachal Pradesh", 16), ("Christ Church", "Heritage", "See the landmark church overlooking The Ridge.", "The Ridge, Shimla", 0)], "Cultural": [("Viceregal Lodge", "Heritage", "Visit the historic building and grounds subject to visitor timings.", "Shimla, Himachal Pradesh", 3), ("Christ Church", "Heritage", "See the landmark church on The Ridge.", "The Ridge, Shimla", 0)]},
    "dharamshala": {"Nature": [("Dal Lake", "Lake", "A small forest-fringed lake near Naddi; check seasonal water levels.", "Naddi, Himachal Pradesh", 11), ("Bhagsu Waterfall", "Waterfall trail", "Walk to the waterfall from Bhagsunag village on the marked route.", "Bhagsunag, Himachal Pradesh", 3), ("Naddi View Point", "Mountain viewpoint", "Enjoy views towards the Dhauladhar range when skies are clear.", "Naddi, Dharamshala", 10)], "Cultural": [("Tsuglagkhang Complex", "Cultural centre", "Explore the monastery complex and visitor areas respectfully.", "McLeod Ganj, Himachal Pradesh", 2), ("Norbulingka Institute", "Arts and crafts", "Discover Tibetan arts, workshops and landscaped grounds.", "Sidhpur, Dharamshala", 7)]},
    "udaipur": {"Romantic": [("Lake Pichola", "Lake views", "Enjoy the lakefront and scenic views around the old city.", "Udaipur, Rajasthan", 0), ("Sajjangarh Monsoon Palace", "Sunset viewpoint", "A hilltop viewpoint overlooking the city and lakes.", "Udaipur, Rajasthan", 10), ("Saheliyon Ki Bari", "Garden", "Walk through the historic garden and fountains.", "Udaipur, Rajasthan", 4)], "Cultural": [("City Palace", "Palace museum", "Explore palace courtyards, galleries and lakeside architecture.", "Udaipur, Rajasthan", 0), ("Jagdish Temple", "Temple", "Visit the historic temple near the City Palace.", "Udaipur, Rajasthan", 1)]},
    "delhi": {"Cultural": [("Humayun's Tomb", "UNESCO heritage", "Explore the Mughal garden-tomb complex.", "Nizamuddin, New Delhi", 8), ("Qutub Minar", "UNESCO heritage", "Visit the historic minaret and surrounding archaeological complex.", "Mehrauli, New Delhi", 15), ("Red Fort", "Fort", "Discover the historic fort complex in Old Delhi.", "Old Delhi", 0), ("National Museum", "Museum", "Explore collections covering India's history and art.", "Janpath, New Delhi", 5)]},
    "mumbai": {"Cultural": [("Gateway of India", "Landmark", "Visit the waterfront monument and harbour promenade.", "Colaba, Mumbai", 0), ("Chhatrapati Shivaji Maharaj Vastu Sangrahalaya", "Museum", "Explore art, archaeology and natural-history collections.", "Fort, Mumbai", 2), ("Elephanta Caves", "UNESCO heritage", "Take the authorised ferry to the cave complex; check ferry schedules.", "Elephanta Island, Mumbai", 11)], "Nature": [("Sanjay Gandhi National Park", "Nature park", "Explore permitted trails and visitor areas within the park.", "Borivali, Mumbai", 25), ("Marine Drive", "Seafront promenade", "Enjoy the public coastal promenade.", "South Mumbai", 2)]},
    "munnar": {"Nature": [("Eravikulam National Park", "Mountain park", "Explore visitor trails and viewpoints subject to park access and seasonal closures.", "Munnar, Kerala", 8), ("Mattupetty Dam", "Lake and hills", "Enjoy the reservoir landscape and nearby viewpoints.", "Mattupetty, Munnar", 13), ("Tea Museum", "Tea heritage", "Learn about the region's tea-growing history.", "Munnar, Kerala", 2)]},
    "darjeeling": {"Nature": [("Tiger Hill", "Mountain viewpoint", "Visit the famous sunrise viewpoint; visibility depends on weather.", "Darjeeling, West Bengal", 11), ("Batasia Loop", "Garden and railway", "See the landscaped railway loop and mountain views.", "Darjeeling, West Bengal", 5), ("Padmaja Naidu Himalayan Zoological Park", "Wildlife park", "Visit the conservation-focused mountain zoo.", "Darjeeling, West Bengal", 3)], "Cultural": [("Darjeeling Himalayan Railway", "Heritage railway", "Explore the heritage railway experience; check current operating services.", "Darjeeling, West Bengal", 0), ("Himalayan Mountaineering Institute", "Museum", "Discover mountaineering history and exhibits.", "Darjeeling, West Bengal", 3)]},
    "kochi": {"Cultural": [("Fort Kochi", "Heritage district", "Explore colonial-era streets, galleries and waterfront lanes.", "Fort Kochi, Kerala", 0), ("Mattancherry Palace", "Museum", "Visit the historic palace and mural galleries.", "Mattancherry, Kochi", 3), ("Jew Town", "Historic market", "Walk the heritage lanes and local shops.", "Mattancherry, Kochi", 3)]},
    "spiti valley": {"Nature": [("Key Monastery", "Monastery", "Explore the hilltop monastery; check seasonal road access.", "Kibber, Spiti, Himachal Pradesh", 14), ("Chandratal Lake", "High-altitude lake", "A remote alpine lake; access is seasonal and weather dependent.", "Lahaul and Spiti, Himachal Pradesh", 90), ("Dhankar Monastery", "Heritage viewpoint", "Visit the historic monastery above the valley.", "Dhankar, Spiti, Himachal Pradesh", 32)]},
    "kasol": {"Nature": [("Manikaran Sahib", "Cultural and riverside", "Visit the well-known riverside pilgrimage complex.", "Manikaran, Himachal Pradesh", 4), ("Tosh", "Mountain village", "Explore the village setting and mountain scenery.", "Tosh, Parvati Valley", 20), ("Chalal", "Village walk", "Walk to the nearby village on established paths.", "Chalal, Parvati Valley", 2)]},
    "dalhousie": {"Nature": [("Khajjiar", "Meadow", "Enjoy the open meadow and forested surroundings.", "Khajjiar, Himachal Pradesh", 22), ("Dainkund Peak", "Viewpoint", "Visit the high viewpoint subject to weather and trail conditions.", "Dalhousie, Himachal Pradesh", 12), ("Panchpula", "Waterfall and picnic spot", "Explore the local stream and picnic area.", "Dalhousie, Himachal Pradesh", 3)]},
    "jaisalmer": {"Cultural": [("Jaisalmer Fort", "Fort", "Explore the living fort and its historic lanes.", "Jaisalmer, Rajasthan", 0), ("Patwon Ki Haveli", "Heritage mansion", "Discover the carved merchant havelis.", "Jaisalmer, Rajasthan", 1), ("Gadisar Lake", "Lake", "Enjoy the historic lake and its ghats.", "Jaisalmer, Rajasthan", 2)]},
    "nainital": {"Nature": [("Naini Lake", "Lake", "Enjoy the central lakefront and permitted boating options.", "Nainital, Uttarakhand", 0), ("Snow View Point", "Viewpoint", "See Himalayan views when weather permits.", "Nainital, Uttarakhand", 3), ("Naina Devi Temple", "Temple", "Visit the temple beside the lake.", "Nainital, Uttarakhand", 0)]},
    "kashmir": {"Nature": [("Dal Lake", "Lake", "Explore the lakefront and authorised shikara experiences.", "Srinagar, Jammu and Kashmir", 0), ("Mughal Gardens", "Garden", "Visit Srinagar's historic terraced gardens.", "Srinagar, Jammu and Kashmir", 8), ("Gulmarg", "Mountain resort", "Plan a day trip subject to weather and road conditions.", "Gulmarg, Jammu and Kashmir", 50)]},
    "pondicherry": {"Cultural": [("White Town", "Heritage district", "Walk the French-quarter streets and waterfront lanes.", "Puducherry, India", 0), ("Promenade Beach", "Seafront", "Enjoy the public seaside promenade.", "Puducherry, India", 1), ("Auroville", "Community and culture", "Visit the visitor centre and public areas.", "Auroville, Tamil Nadu", 12)]}
}

@app.route("/api/place-image")
def destination_place_image():
    title = request.args.get("title", "").strip()
    if not title or len(title) > 120:
        return response("A valid place title is required.", 400)
    # Resolve common display names to the matching encyclopaedia article title.
    aliases = {
        "the ridge": "The Ridge, Shimla",
        "jakhu temple": "Jakhu Temple",
        "kufri": "Kufri",
        "christ church": "Christ Church, Shimla",
        "viceregal lodge": "Viceregal Lodge",
        "naddi view point": "Naddi View Point",
        "white town": "White Town, Puducherry",
        "promenade beach": "Promenade Beach, Puducherry"
    }
    article_title = aliases.get(title.casefold(), title)
    image_url = wikipedia_thumbnail(article_title)
    return response("Destination image lookup complete.", title=title, image_url=image_url,
                    image_source="Wikipedia article thumbnail" if image_url else "No verified article thumbnail found")


@app.route("/api/activities")
def destination_activities():
    destination = request.args.get("destination", "").strip()
    preference = request.args.get("preference", "Nature").strip().title()
    if not destination:
        return response("Choose a destination first.", 400)
    catalog = ACTIVITY_CATALOG.get(destination.lower(), {})
    activities = list(catalog.get(preference) or catalog.get("Cultural") or catalog.get("Nature") or [])
    # Always return at least three distinct destination-specific ideas when the
    # destination has a curated catalogue; otherwise label the ideas honestly.
    for values in catalog.values():
        for item in values:
            if all(existing[0].casefold() != item[0].casefold() for existing in activities):
                activities.append(item)
            if len(activities) >= 4:
                break
        if len(activities) >= 4:
            break
    generic_ideas = [
        (f"{destination} heritage and town walk", "Sightseeing", f"Explore notable public landmarks, local markets and neighbourhoods in {destination}.", destination, 2),
        (f"{destination} local nature stop", "Nature", f"Add a nearby park, viewpoint or nature area in {destination}; verify the exact site locally.", destination, 5),
        (f"{destination} museum or cultural centre", "Culture", f"Discover local history, crafts and traditions in {destination}; check visitor access before travelling.", destination, 3)
    ]
    for idea in generic_ideas:
        if len(activities) >= 3:
            break
        if all(existing[0].casefold() != idea[0].casefold() for existing in activities):
            activities.append(idea)
    result = []
    for item in activities[:4]:
        title = item[0].replace("’", "'")
        result.append({"name": item[0], "category": item[1], "description": item[2], "location": item[3],
                       "distance_km": item[4], "image_url": None,
                       "image_source": "Wikimedia article thumbnail (loaded on demand)"})
    return response("Destination-specific activity ideas loaded.", destination=destination, preference=preference,
        is_sample=True, activities=result)


def generate_itinerary(destination, days):
    """
    Starter itinerary generator.
    This is rule-based sample content, not an AI model yet.
    We will integrate the AI service in a later step.
    """

    suggestions = {
        "manali": [
            "Explore Mall Road and nearby local markets",
            "Visit Hadimba Temple and Old Manali",
            "Enjoy Solang Valley and mountain views",
            "Explore Naggar and local attractions"
        ],
        "jaipur": [
            "Explore Amber Fort and its surroundings",
            "Visit City Palace and Jantar Mantar",
            "Explore Hawa Mahal and local markets",
            "Visit Nahargarh Fort and nearby attractions"
        ],
        "goa": [
            "Explore popular beaches and local cafes",
            "Visit historic churches and Old Goa",
            "Enjoy local markets and coastal sightseeing",
            "Explore South Goa beaches"
        ],
        "rishikesh": [
            "Visit Ram Jhula and Lakshman Jhula",
            "Explore Triveni Ghat and local temples",
            "Visit nearby nature and river viewpoints",
            "Explore local cafes and markets"
        ]
    }

    places = suggestions.get(
        destination.lower(),
        [
            f"Explore popular attractions in {destination}",
            f"Discover local culture and markets in {destination}",
            f"Visit nearby sightseeing locations in {destination}"
        ]
    )

    itinerary = []

    for day in range(days):
        itinerary.append({
            "day": day + 1,
            "title": f"Day {day + 1} in {destination}",
            "activities": [places[day % len(places)]]
        })

    return itinerary


# --------------------------------------------------
# 4. WEBSITE HOME PAGE
# --------------------------------------------------

@app.route("/")
def home():
    return render_template("index.html")


@app.route("/api/health")
def health():
    smtp_ready = all((os.getenv(key) or "").strip() for key in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD"))
    return response("YAATRA backend is running.", email_configured=smtp_ready)


# --------------------------------------------------
# 5. USER REGISTRATION
# --------------------------------------------------

@app.route("/api/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or {}

    name = str(data.get("name", "")).strip()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))
    phone = str(data.get("phone", "")).strip()

    if not name or not email or not password:
        return response("Please fill all required fields.", 400)

    if not valid_email(email):
        return response("Enter a valid email address.", 400)

    if len(password) < 8:
        return response(
            "Password must contain at least 8 characters.", 400
        )

    db = get_db()

    try:
        cursor = db.execute("""
            INSERT INTO users (name, email, password, phone, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (
            name,
            email,
            generate_password_hash(password),
            phone,
            current_date()
        ))

        db.commit()
        user_id = cursor.lastrowid

        session.clear()
        session["user_id"] = user_id
        session.permanent = True
        try:
            send_email(email, "Welcome to YAATRA", f"Hello {name},\n\nWelcome to YAATRA! Your account has been created. Start planning your next journey with us.\n\nTeam YAATRA")
        except Exception:
            app.logger.exception("Unable to send welcome email")

        return response(
            "Account created successfully.",
            201,
            user={
                "id": user_id,
                "name": name,
                "email": email,
                "phone": phone
            }
        )

    except sqlite3.IntegrityError:
        return response("Email is already registered.", 409)

    finally:
        db.close()


# --------------------------------------------------
# 6. USER LOGIN
# --------------------------------------------------

@app.route("/api/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}

    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))

    db = get_db()

    user = db.execute(
        "SELECT * FROM users WHERE email = ?",
        (email,)
    ).fetchone()

    db.close()

    if not user or not check_password_hash(
        user["password"], password
    ):
        return response("Incorrect email or password.", 401)

    session.clear()
    session["user_id"] = user["id"]
    session.permanent = True

    return response(
        "Login successful.",
        user={
            "id": user["id"],
            "name": user["name"],
            "email": user["email"],
            "phone": user["phone"]
        }
    )


# --------------------------------------------------
# 7. LOGOUT
# --------------------------------------------------

@app.route("/api/logout", methods=["POST"])
def logout():
    session.clear()
    return response("Logged out successfully.")


# --------------------------------------------------
# 8. USER PROFILE
# --------------------------------------------------

@app.route("/api/me")
@login_required
def get_profile():
    db = get_db()

    user = db.execute("""
        SELECT id, name, email, phone, created_at
        FROM users WHERE id = ?
    """, (session["user_id"],)).fetchone()

    db.close()

    if not user:
        session.clear()
        return response("User not found.", 404)

    return response("Profile loaded.", user=dict(user))


@app.route("/api/profile", methods=["PUT"])
@login_required
def update_profile():
    data = request.get_json(silent=True) or {}

    name = str(data.get("name", "")).strip()
    phone = str(data.get("phone", "")).strip()

    if not name:
        return response("Name is required.", 400)

    db = get_db()

    db.execute("""
        UPDATE users
        SET name = ?, phone = ?
        WHERE id = ?
    """, (name, phone, session["user_id"]))

    db.commit()
    db.close()

    return response("Profile updated successfully.")


@app.route("/api/change-password", methods=["POST"])
@login_required
def change_password():
    data = request.get_json(silent=True) or {}

    old_password = str(data.get("old_password", ""))
    new_password = str(data.get("new_password", ""))

    if len(new_password) < 8:
        return response("New password must be at least 8 characters.", 400)

    db = get_db()

    user = db.execute(
        "SELECT password FROM users WHERE id = ?",
        (session["user_id"],)
    ).fetchone()

    if not user or not check_password_hash(
        user["password"], old_password
    ):
        db.close()
        return response("Current password is incorrect.", 401)

    db.execute("""
        UPDATE users SET password = ?
        WHERE id = ?
    """, (
        generate_password_hash(new_password),
        session["user_id"]
    ))

    db.commit()
    db.close()

    return response("Password changed successfully.")


# --------------------------------------------------
# 9. HOTEL LISTINGS
# --------------------------------------------------

@app.route("/api/destinations")
def destination_suggestions():
    query = request.args.get("q", "").strip().lower()
    matches = [name for name in DESTINATIONS if name.lower().startswith(query)] if query else DESTINATIONS[:15]
    return response("Destination suggestions loaded.", suggestions=matches[:30])


@app.route("/api/hotels")
def get_hotels():
    destination = request.args.get("destination", "").strip()
    maximum_price = request.args.get("max_price", type=float)
    price_band = request.args.get("price_band", "").lower()

    if destination:
        ensure_destination_hotels(destination)

    db = get_db()

    query = "SELECT * FROM hotels WHERE 1=1"
    parameters = []

    if destination:
        query += " AND LOWER(destination) LIKE LOWER(?)"
        parameters.append(f"%{destination}%")

    if maximum_price is not None:
        if maximum_price < 0:
            db.close()
            return response("Invalid maximum price.", 400)

        query += " AND price_per_night <= ?"
        parameters.append(maximum_price)

    if price_band in ("low", "medium", "high"):
        # Per-room nightly sample price bands; disjoint so a property cannot appear in multiple tiers.
        bounds = {"low": (0, 1800), "medium": (1800, 3200), "high": (3200, float("inf"))}
        lower, upper = bounds[price_band]
        query += " AND price_per_night >= ?"
        parameters.append(lower)
        if upper != float("inf"):
            query += " AND price_per_night < ?"
            parameters.append(upper)
    query += " ORDER BY price_per_night ASC, rating DESC"

    hotels = db.execute(query, parameters).fetchall()
    db.close()

    results = []

    for hotel in hotels:
        item = dict(hotel)
        item["amenities"] = item["amenities"].split(",")
        item["gallery"] = json.loads(item.get("gallery_json") or "[]")
        results.append(item)

    return response("Hotels loaded.", hotels=results)


# --------------------------------------------------
# 10. TRANSPORT OPTIONS
# --------------------------------------------------

AIR_SERVICE_CITIES = {
    "agra", "ahmedabad", "amritsar", "bengaluru", "bhopal", "bhubaneswar",
    "chandigarh", "chennai", "coimbatore", "darjeeling", "dehradun", "delhi",
    "dharamshala", "goa", "guwahati", "hyderabad", "indore", "jaipur", "jammu",
    "jodhpur", "kochi", "kolkata", "leh", "lucknow", "manali", "mangalore",
    "mumbai", "nagpur", "patna", "pune", "shimla", "srinagar", "udaipur",
    "varanasi", "vijayawada", "visakhapatnam", "thiruvananthapuram"
}

def has_air_service(origin, destination, distance):
    """Conservative city/nearby-airport heuristic; never implies a direct flight."""
    return (distance >= 120 and origin.strip().lower() in AIR_SERVICE_CITIES
            and destination.strip().lower() in AIR_SERVICE_CITIES)


@app.route("/api/transport")
def get_transport():
    origin = request.args.get("origin", "").strip()
    destination = request.args.get("destination", "").strip()
    distance = request.args.get("distance_km", type=float)
    travellers = request.args.get("travellers", default=1, type=int)
    if travellers < 1 or travellers > 20:
        return response("Invalid number of travellers.", 400)
    if distance is None or distance <= 0:
        distance = 300.0
    distance = min(distance, 5000.0)
    hours = {"bus": distance / 45, "train": distance / 60, "flight": max(1.5, distance / 650 + 1.0), "car": distance / 50, "cab": distance / 45}
    # Illustrative India-wide estimates: train is normally lower than an intercity bus.
    per_person = {
        "train": max(80, distance * 0.85),
        "bus": max(150, distance * 1.35),
        "flight": max(2800, 1800 + distance * 4.2),
        "car": max(300, distance * 8.0),
        "cab": max(500, distance * 13.0),
    }
    options = []
    for mode in ("train", "bus", "flight", "car", "cab"):
        if mode == "flight" and not has_air_service(origin, destination, distance):
            continue
        options.append({"mode": mode, "estimated_cost": round(per_person[mode] * travellers),
                        "estimated_duration_hours": round(hours[mode], 1), "origin": origin,
                        "destination": destination, "is_estimate": True,
                        "availability_note": ("Air service may be available near both endpoints; direct flights and schedules are not guaranteed. Check airlines." if mode == "flight" else "Illustrative route estimate; check actual schedules and service availability.")})
    options.append({"mode": "skip", "estimated_cost": 0, "estimated_duration_hours": 0, "origin": origin, "destination": destination, "is_estimate": True, "availability_note": "Arrange your own travel."})
    return response("Transport comparisons loaded.", options=options, distance_km=round(distance, 1), is_sample=True)


# --------------------------------------------------
# 11. AI TRIP PLANNING STARTER
# --------------------------------------------------

@app.route("/api/plan", methods=["POST"])
@login_required
def plan_trip():
    data = request.get_json(silent=True) or {}

    origin = str(data.get("origin", "")).strip()
    destination = str(data.get("destination", "")).strip()

    try:
        travellers = int(data.get("travellers", 1))
        budget = float(data.get("budget", 0))
    except (ValueError, TypeError):
        return response("Invalid traveller or budget value.", 400)

    try:
        start = datetime.strptime(
            data.get("start_date", ""), "%Y-%m-%d"
        ).date()

        end = datetime.strptime(
            data.get("end_date", ""), "%Y-%m-%d"
        ).date()

    except (ValueError, TypeError):
        return response("Please provide valid travel dates.", 400)

    if not origin or not destination:
        return response("Starting city and destination are required.", 400)

    if travellers < 1 or travellers > 20:
        return response("Travellers must be between 1 and 20.", 400)

    if budget <= 0:
        return response("Enter a valid trip budget.", 400)

    if end < start or start < datetime.now().date():
        return response("Please select valid future travel dates.", 400)

    days = (end - start).days + 1

    if days > 30:
        return response("Maximum trip duration is 30 days.", 400)

    preference = str(data.get("preference", data.get("trip_type", "Nature"))).strip().lower()
    itinerary = generate_itinerary(destination, days)
    preference_activities = {
        "family": ["Choose a family-friendly museum, park or easy sightseeing stop", "Plan a relaxed local food and cultural experience"],
        "adventure": ["Explore a guided outdoor activity suitable for your group", "Add a nature trail or viewpoint after checking local conditions"],
        "culture": ["Explore a local heritage site and guided cultural walk", "Visit a museum, craft market or historic neighbourhood"],
        "relaxation": ["Keep time for a relaxed scenic stop and local cafe", "Choose a low-travel day around a peaceful attraction"],
        "romantic": ["Plan a relaxed scenic viewpoint or garden visit", "Leave time for a peaceful waterfront or sunset walk"],
        "nature": ["Visit a nearby nature viewpoint or garden", "Add a scenic walk suitable for your group"]
    }
    selected_activities = preference_activities.get(preference, preference_activities["nature"])
    for day_item in itinerary:
        day_item["activities"].append(selected_activities[(day_item["day"]-1) % len(selected_activities)])

    # Starter expense estimates. These are not live prices.
    expenses = {
        "transport": 0,
        "hotel": 0,
        "food": days * travellers * 600,
        "sightseeing": days * travellers * (550 if budget / max(1, days * travellers) > 2500 else 300),
        "local_travel": days * travellers * 180,
        "contingency": round(budget * 0.08)
    }

    total = sum(expenses.values())

    return response(
        "Your starter itinerary is ready.",
        trip={
            "origin": origin,
            "destination": destination,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "travellers": travellers,
            "days": days,
            "budget": budget,
            "expenses": expenses,
            "estimated_total": total,
            "itinerary": itinerary,
            "preference": preference,
            "budget_level": "premium" if budget / max(1, days * travellers) > 3000 else "comfort" if budget / max(1, days * travellers) > 1200 else "budget",
            "ai_generated": False
        }
    )


# --------------------------------------------------
# 12. SAVE TRIP
# --------------------------------------------------

@app.route("/api/trips", methods=["POST"])
@login_required
def save_trip():
    data = request.get_json(silent=True) or {}

    required = ["origin", "destination"]

    if any(not data.get(field) for field in required):
        return response("Origin and destination are required.", 400)

    expenses = data.get("expenses", {})
    itinerary = data.get("itinerary", [])
    request_key = str(data.get("request_key", "")).strip()[:120]

    if not isinstance(expenses, dict) or not isinstance(itinerary, list):
        return response("Invalid trip details.", 400)

    try:
        budget = float(data.get("budget", 0))
        travellers = int(data.get("travellers", 1))
    except (ValueError, TypeError):
        return response("Invalid budget or traveller count.", 400)

    if budget < 0 or travellers < 1 or travellers > 20:
        return response("Invalid budget or traveller count.", 400)

    title = f"{data['destination']} Trip"

    db = get_db()
    db.execute("BEGIN IMMEDIATE")

    # A stable client request key makes trip creation idempotent. Repeated
    # clicks/retries return the original trip instead of inserting duplicates.
    if request_key:
        existing = db.execute(
            "SELECT trip_id FROM trip_requests WHERE user_id = ? AND request_key = ?",
            (session["user_id"], request_key)
        ).fetchone()
        if existing:
            db.close()
            return response("Trip was already saved.", 200, trip_id=existing["trip_id"], duplicate=True)

    cursor = db.execute("""
        INSERT INTO trips (
            user_id, title, origin, destination,
            start_date, end_date, travellers, budget,
            transport, hotel_id, expenses, itinerary,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        session["user_id"],
        title,
        data["origin"],
        data["destination"],
        data.get("start_date", ""),
        data.get("end_date", ""),
        travellers,
        budget,
        data.get("transport", "skip"),
        data.get("hotel_id"),
        json.dumps(expenses),
        json.dumps(itinerary),
        current_date()
    ))

    trip_id = cursor.lastrowid
    if request_key:
        db.execute(
            "INSERT INTO trip_requests (user_id, request_key, trip_id, created_at) VALUES (?, ?, ?, ?)",
            (session["user_id"], request_key, trip_id, current_date())
        )
    db.commit()
    db.close()

    return response("Trip saved successfully.", 201, trip_id=trip_id)


# --------------------------------------------------
# 13. MY TRIPS
# --------------------------------------------------

@app.route("/api/trips")
@login_required
def my_trips():
    db = get_db()

    trips = db.execute("""
        SELECT trips.*, hotels.name AS hotel_name
        FROM trips
        LEFT JOIN hotels ON hotels.id = trips.hotel_id
        WHERE trips.user_id = ?
        ORDER BY trips.id DESC
    """, (session["user_id"],)).fetchall()

    db.close()

    results = []

    for trip in trips:
        item = dict(trip)
        item["expenses"] = json.loads(item["expenses"] or "{}")
        item["itinerary"] = json.loads(item["itinerary"] or "[]")
        item["estimated_total"] = round(sum(
            float(value) for value in item["expenses"].values()
            if isinstance(value, (int, float))
        ), 2)
        results.append(item)

    return response("Your trips loaded.", trips=results)


@app.route("/api/trips/<int:trip_id>", methods=["DELETE"])
@login_required
def delete_trip(trip_id):
    db = get_db()
    owned = db.execute(
        "SELECT id FROM trips WHERE id = ? AND user_id = ?",
        (trip_id, session["user_id"])
    ).fetchone()
    if not owned:
        db.close()
        return response("Trip not found.", 404)
    # A demo trip and its demo booking history are removed together.
    db.execute("DELETE FROM bookings WHERE trip_id = ? AND user_id = ?", (trip_id, session["user_id"]))
    db.execute("DELETE FROM trips WHERE id = ? AND user_id = ?", (trip_id, session["user_id"]))
    db.commit()
    db.close()
    return response("Trip and its demo booking history deleted.")


# --------------------------------------------------
# 14. CREATE BOOKING RECORD
# --------------------------------------------------

@app.route("/api/bookings", methods=["POST"])
@login_required
def create_booking():
    data = request.get_json(silent=True) or {}

    try:
        trip_id = int(data.get("trip_id"))
    except (ValueError, TypeError):
        return response("Valid trip ID is required.", 400)

    db = get_db()

    trip = db.execute("""
        SELECT * FROM trips
        WHERE id = ? AND user_id = ?
    """, (trip_id, session["user_id"])).fetchone()

    if not trip:
        db.close()
        return response("Trip not found.", 404)

    hotel_id = data.get("hotel_id")
    hotel = None

    if hotel_id is not None:
        try:
            hotel_id = int(hotel_id)
        except (ValueError, TypeError):
            db.close()
            return response("Invalid hotel ID.", 400)

        hotel = db.execute(
            "SELECT id, name FROM hotels WHERE id = ?",
            (hotel_id,)
        ).fetchone()

        if not hotel:
            db.close()
            return response("Hotel not found.", 404)

    try:
        total_amount = float(data.get("total_amount", trip["budget"]))
    except (ValueError, TypeError):
        db.close()
        return response("Invalid booking amount.", 400)

    if total_amount < 0:
        db.close()
        return response("Invalid booking amount.", 400)
    if total_amount > float(trip["budget"] or 0):
        db.close()
        return response("Estimated booking amount exceeds the saved trip budget.", 400)

    payment_mode = str(data.get("payment_mode", "Cash on Arrival")).strip()
    allowed_payment_modes = {"Cash on Arrival", "Demo UPI", "Demo Card"}
    if payment_mode not in allowed_payment_modes:
        db.close()
        return response("Choose a valid demo payment option.", 400)

    user = db.execute("SELECT name,email FROM users WHERE id=?", (session["user_id"],)).fetchone()
    recipient_email = str(data.get("recipient_email") or user["email"]).strip().lower()
    if not valid_email(recipient_email):
        db.close()
        return response("Enter a valid confirmation email address.", 400)

    reference = make_booking_reference()

    cursor = db.execute("""
        INSERT INTO bookings (
            booking_ref, user_id, trip_id, hotel_id,
            status, total_amount, payment_mode, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        reference,
        session["user_id"],
        trip_id,
        hotel_id,
        "Confirmed",
        total_amount,
        payment_mode,
        current_date()
    ))

    db.commit()
    booking_id = cursor.lastrowid
    db.close()
    email_sent = False
    itinerary_items = json.loads(trip["itinerary"] or "[]")
    itinerary_text = "\n".join(
        f"Day {item.get('day', index + 1)}: " + "; ".join(item.get("activities", []))
        for index, item in enumerate(itinerary_items)
    ) or "No itinerary activities were saved."
    try:
        email_sent = send_email(recipient_email, "Welcome to YAATRA - Your trip details",
            f"Hello {user['name']},\n\nWelcome to YAATRA! Your trip has been confirmed in our demo planner.\n\nTRIP DETAILS\nFrom: {trip['origin']}\nDestination: {trip['destination']}\nTravel dates: {trip['start_date']} to {trip['end_date']}\nTravellers: {trip['travellers']}\nTransport: {trip['transport']}\nHotel: {hotel['name'] if hotel_id and hotel else 'Not selected'}\nBooking reference: {reference}\nEstimated total: INR {total_amount:,.0f}\nPayment option: {payment_mode} (demo only).\n\nSUGGESTED ITINERARY\n{itinerary_text}\n\nThis is a demo booking, not a real reservation or payment.\n\nThank you for planning with YAATRA.\nHappy travels,\nTeam YAATRA")
    except Exception:
        app.logger.exception("Unable to send booking confirmation email")

    return response(
        "Demo booking record created successfully.",
        201,
        email_sent=email_sent,
        email_message=("Trip confirmation email sent." if email_sent else "Booking saved. Email was not sent; configure SMTP settings to enable email delivery."),
        booking={
            "id": booking_id,
            "booking_ref": reference,
            "status": "Confirmed",
            "total_amount": total_amount,
            "payment_mode": payment_mode + " (demo only)"
        }
    )


# --------------------------------------------------
# 15. BOOKING HISTORY
# --------------------------------------------------

@app.route("/api/bookings")
@login_required
def booking_history():
    db = get_db()

    bookings = db.execute("""
        SELECT
            bookings.*,
            trips.destination,
            hotels.name AS hotel_name
        FROM bookings
        JOIN trips ON bookings.trip_id = trips.id
        LEFT JOIN hotels ON bookings.hotel_id = hotels.id
        WHERE bookings.user_id = ?
        ORDER BY bookings.id DESC
    """, (session["user_id"],)).fetchall()

    db.close()

    return response(
        "Booking history loaded.",
        bookings=[dict(item) for item in bookings]
    )


# --------------------------------------------------
# 16. APPLICATION ERROR HANDLING
# --------------------------------------------------

@app.errorhandler(404)
def not_found(error):
    if request.path.startswith("/api/"):
        return response("API endpoint not found.", 404)

    return "Page not found.", 404


@app.errorhandler(500)
def server_error(error):
    app.logger.exception("Internal server error")

    if request.path.startswith("/api/"):
        return response("Internal server error.", 500)

    return "Something went wrong.", 500


# --------------------------------------------------
# 17. START SERVER
# --------------------------------------------------

init_db()

if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=5000,
        debug=os.getenv("FLASK_DEBUG", "false").lower() == "true"
    )