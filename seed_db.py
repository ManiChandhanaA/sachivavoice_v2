"""Seed realistic sample Visakhapatnam / Pendurthi Sachivalayam data."""
import os
import sqlite3
from datetime import datetime, timedelta

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.db")


def init_and_seed(force: bool = False) -> None:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS sachivalayams (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            ward_or_village TEXT NOT NULL,
            mandal TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS employees (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sachivalayam_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            role TEXT NOT NULL,
            status_today TEXT NOT NULL DEFAULT 'present',
            return_note_te TEXT DEFAULT '',
            return_note_en TEXT DEFAULT '',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS services (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name_en TEXT NOT NULL,
            name_te TEXT NOT NULL,
            docs_en TEXT NOT NULL,
            docs_te TEXT NOT NULL,
            sla_days INTEGER NOT NULL,
            handling_role TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            app_no TEXT UNIQUE NOT NULL,
            citizen_name TEXT NOT NULL,
            phone TEXT NOT NULL,
            ward TEXT NOT NULL,
            service_name TEXT NOT NULL,
            status TEXT NOT NULL,
            rejection_reason_en TEXT DEFAULT '',
            missing_doc_te TEXT DEFAULT '',
            missing_doc_en TEXT DEFAULT '',
            sla_days INTEGER NOT NULL DEFAULT 7,
            rejection_count INTEGER NOT NULL DEFAULT 0,
            submitted_on TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS complaints (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            complaint_no TEXT UNIQUE NOT NULL,
            category TEXT NOT NULL,
            landmark TEXT NOT NULL,
            ward TEXT NOT NULL,
            description_te TEXT NOT NULL,
            description_en TEXT NOT NULL,
            phone TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open',
            sla_days INTEGER NOT NULL DEFAULT 3,
            photo_url TEXT DEFAULT '',
            department_desk TEXT DEFAULT 'Drinking Water / RWS Wing',
            assigned_staff TEXT DEFAULT 'K. Suresh (Panchayat Secretary)',
            letter_body TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            resolved_at TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS escalations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_no TEXT UNIQUE NOT NULL,
            app_no TEXT DEFAULT '',
            citizen_name TEXT NOT NULL,
            phone TEXT NOT NULL,
            ward TEXT NOT NULL,
            summary_te TEXT NOT NULL,
            summary_en TEXT NOT NULL,
            is_anonymous INTEGER NOT NULL DEFAULT 1,
            consent_given INTEGER NOT NULL DEFAULT 1,
            target_desk TEXT NOT NULL DEFAULT 'APSHRC Oversight',
            status TEXT NOT NULL DEFAULT 'escalated',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ref_no TEXT NOT NULL,
            channel TEXT NOT NULL,
            message_te TEXT NOT NULL,
            message_en TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS stats (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            trips_saved INTEGER NOT NULL DEFAULT 12,
            audio_deleted_count INTEGER NOT NULL DEFAULT 18,
            masked_views_count INTEGER NOT NULL DEFAULT 24,
            anonymous_count INTEGER NOT NULL DEFAULT 3,
            pii_blocked_count INTEGER NOT NULL DEFAULT 2
        );
        """
    )

    # Ensure new v2 columns exist even if an older app.db is present
    cols = [r[1] for r in cur.execute("PRAGMA table_info(complaints)").fetchall()]
    if "department_desk" not in cols:
        cur.execute("ALTER TABLE complaints ADD COLUMN department_desk TEXT DEFAULT 'General Sachivalayam Desk'")
    if "letter_body" not in cols:
        cur.execute("ALTER TABLE complaints ADD COLUMN letter_body TEXT DEFAULT ''")
    if "assigned_staff" not in cols:
        cur.execute("ALTER TABLE complaints ADD COLUMN assigned_staff TEXT DEFAULT 'K. Suresh (Panchayat Secretary)'")
    conn.commit()

    cur.execute("SELECT COUNT(*) FROM sachivalayams")
    if cur.fetchone()[0] > 0 and not force:
        conn.close()
        return

    if force:
        for tbl in [
            "sachivalayams",
            "employees",
            "services",
            "applications",
            "complaints",
            "escalations",
            "notifications",
            "stats",
        ]:
            cur.execute(f"DELETE FROM {tbl}")

    now = datetime.now()
    fmt = lambda d: d.strftime("%Y-%m-%d %H:%M")

    cur.executemany(
        "INSERT INTO sachivalayams (name, ward_or_village, mandal) VALUES (?, ?, ?)",
        [
            ("Pendurthi Sachivalayam-1", "Ward 4, Pendurthi", "Pendurthi"),
            ("Gajuwaka Sachivalayam-3", "Ward 12, Gajuwaka", "Gajuwaka"),
            ("Anakapalli Rural-2", "Village 2, Anakapalli", "Anakapalli"),
        ],
    )

    cur.executemany(
        "INSERT INTO employees (sachivalayam_id, name, role, status_today, return_note_te, return_note_en, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (1, "R. Srinivas", "VRO", "present", "ఈరోజు కార్యాలయంలో అందుబాటులో ఉన్నారు.", "Available at office today.", fmt(now)),
            (1, "P. Lakshmi", "Welfare Assistant", "on_leave", "ఈరోజు సెలవులో ఉన్నారు. రేపు ఉదయం 10 గంటలకు వస్తారు.", "On leave today. Back tomorrow at 10 AM.", fmt(now)),
            (1, "K. Suresh", "Panchayat Secretary", "field_visit", "ఫీల్డ్ విజిట్‌లో ఉన్నారు. మధ్యాహ్నం 3 గంటలకు అందుబాటులో ఉంటారు.", "On field visit. Available after 3 PM.", fmt(now)),
            (1, "M. Padma", "Digital Assistant", "present", "ఈరోజు కార్యాలయంలో అందుబాటులో ఉన్నారు.", "Available at office today.", fmt(now)),
        ],
    )

    cur.executemany(
        "INSERT INTO services (name_en, name_te, docs_en, docs_te, sla_days, handling_role) VALUES (?, ?, ?, ?, ?, ?)",
        [
            (
                "Income Certificate",
                "ఆదాయ ధృవీకరణ పత్రం",
                "Ration card, self-declaration form, salary/income proof (bring ID in person only — never share Aadhaar on phone).",
                "రేషన్ కార్డు, స్వీయ ప్రకటన పత్రం, ఆదాయ వివరాలు తీసుకురండి (గుర్తింపు కార్డు నేరుగా చూపించండి — కాల్‌లో ఆధార్ చెప్పవద్దు).",
                7,
                "VRO",
            ),
            (
                "Caste Certificate",
                "కుల ధృవీకరణ పత్రం",
                "Ration card, school study certificate or family caste proof, application slip.",
                "రేషన్ కార్డు, స్కూల్ సర్టిఫికేట్ లేదా కుటుంబ కుల ధృవీకరణ పత్రం తీసుకురండి.",
                10,
                "VRO",
            ),
            (
                "Residence Certificate",
                "నివాస ధృవీకరణ పత్రం",
                "Electricity bill or rental proof, ration card, passport photo.",
                "కరెంట్ బిల్లు లేదా అద్దె పత్రం, రేషన్ కార్డు, పాస్‌పోర్ట్ ఫోటో తీసుకురండి.",
                7,
                "VRO",
            ),
            (
                "NTR Bharosa Pension",
                "ఎన్టీఆర్ భరోసా పెన్షన్",
                "Bank passbook copy, ration card, age/eligibility proof (bring ID in person).",
                "బ్యాంక్ పాస్‌బుక్ కాపీ, రేషన్ కార్డు, వయస్సు ధృవీకరణ పత్రం నేరుగా తీసుకురండి.",
                15,
                "Welfare Assistant",
            ),
            (
                "Rice Card (Ration)",
                "రైస్ కార్డు (రేషన్)",
                "Existing family card details, address proof, passport photos.",
                "కుటుంబ కార్డు వివరాలు, చిరునామా పత్రం, పాస్‌పోర్ట్ ఫోటోలు తీసుకురండి.",
                15,
                "Digital Assistant",
            ),
        ],
    )

    cur.executemany(
        """
        INSERT INTO applications
        (app_no, citizen_name, phone, ward, service_name, status, rejection_reason_en, missing_doc_te, missing_doc_en, sla_days, rejection_count, submitted_on, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                "GSWS2026-000123",
                "Lakshmamma K.",
                "9876544321",
                "Ward 4, Pendurthi",
                "Income Certificate",
                "rejected",
                "Income self-declaration form not attached and ration card copy is blurred.",
                "స్వీయ ప్రకటన పత్రం జతచేయలేదు మరియు రేషన్ కార్డు కాపీ స్పష్టంగా లేదు.",
                "Attach signed self-declaration and clear ration card copy.",
                7,
                2,
                fmt(now - timedelta(days=11)),
                fmt(now - timedelta(days=1)),
            ),
            (
                "GSWS2026-000124",
                "Narayana Rao",
                "9848011223",
                "Ward 4, Pendurthi",
                "NTR Bharosa Pension",
                "pending",
                "",
                "",
                "",
                15,
                0,
                fmt(now - timedelta(days=18)),
                fmt(now - timedelta(days=2)),
            ),
            (
                "GSWS2026-000125",
                "Satyavathi D.",
                "9908123456",
                "Ward 12, Gajuwaka",
                "Residence Certificate",
                "ready",
                "",
                "",
                "",
                7,
                0,
                fmt(now - timedelta(days=6)),
                fmt(now),
            ),
            (
                "GSWS2026-000126",
                "Venkanna M.",
                "9701556677",
                "Village 2, Anakapalli",
                "Caste Certificate",
                "rejected",
                "School study certificate missing for verification.",
                "ధృవీకరణ కోసం స్కూల్ స్టడీ సర్టిఫికేట్ లేదు.",
                "Bring school study certificate.",
                10,
                1,
                fmt(now - timedelta(days=12)),
                fmt(now - timedelta(days=3)),
            ),
        ],
    )

    cur.executemany(
        """
        INSERT INTO complaints
        (complaint_no, category, landmark, ward, description_te, description_en, phone, status, sla_days, photo_url, created_at, resolved_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                "GV2026-0001",
                "water",
                "Near ZP High School",
                "Ward 4, Pendurthi",
                "మా వీధిలో మూడు రోజులుగా త్రాగునీరు రావడం లేదు.",
                "No drinking water supply on our street for 3 days.",
                "9876500112",
                "open",
                3,
                "",
                fmt(now - timedelta(days=4)),
                "",
            ),
            (
                "GV2026-0002",
                "streetlight",
                "Opposite Ramalayam Temple",
                "Ward 4, Pendurthi",
                "రామాలయం ఎదురుగా వీధి దీపం వెలగడం లేదు.",
                "Streetlight opposite Ramalayam temple is not working.",
                "9440199887",
                "open",
                5,
                "",
                fmt(now - timedelta(days=2)),
                "",
            ),
        ],
    )

    cur.executemany(
        """
        INSERT INTO escalations
        (ticket_no, app_no, citizen_name, phone, ward, summary_te, summary_en, is_anonymous, consent_given, target_desk, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                "ESC2026-0001",
                "GSWS2026-000123",
                "Lakshmamma K.",
                "9876544321",
                "Ward 4, Pendurthi",
                "ఆదాయ ధృవీకరణ పత్రం రెండుసార్లు తిరస్కరించబడింది. పత్రాలు సమర్పించినప్పటికీ ఆలస్యం అవుతోంది.",
                "Income certificate rejected twice despite submitting documents; elder requests senior review.",
                1,
                1,
                "APSHRC Oversight",
                "escalated",
                fmt(now - timedelta(hours=5)),
            ),
        ],
    )

    cur.execute(
        "INSERT INTO stats (id, trips_saved, audio_deleted_count, masked_views_count, anonymous_count, pii_blocked_count) VALUES (1, 12, 18, 24, 3, 2)"
    )

    conn.commit()
    conn.close()


if __name__ == "__main__":
    init_and_seed(force=True)
    print(f"Seeded sample database at {DB_PATH}")