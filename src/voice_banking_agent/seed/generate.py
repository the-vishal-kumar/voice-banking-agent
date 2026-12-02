"""Build the fictional Gyaan Bank: customers, accounts, cards, six months of transactions, loans, tickets.

Deterministic: the same SEED and SEED_AS_OF always produce the same bank, so a bug report
("customer GB0000042, transaction 1234") means the same thing on every machine.

    python -m voice_banking_agent.seed.generate            # rebuild the database from DATABASE_URL
"""

import datetime as dt
import os
import random
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from faker import Faker

from voice_banking_agent.config import refuse_example_secrets

IST = ZoneInfo("Asia/Kolkata")
IFSC_BRANCHES = ["GYAN0000101", "GYAN0000214", "GYAN0000377", "GYAN0000452", "GYAN0000598"]
HISTORY_DAYS = 180

# (description, channel, min, max) for everyday spends
UPI_MERCHANTS = [
    ("Swiggy", 180, 950),
    ("Zomato", 150, 1100),
    ("Blinkit", 90, 1600),
    ("BigBasket", 400, 3200),
    ("Zepto", 80, 1200),
    ("Uber India", 120, 750),
    ("Ola", 100, 650),
    ("IRCTC", 300, 4200),
    ("Airtel Prepaid", 199, 999),
    ("Jio Recharge", 239, 1199),
    ("BESCOM Electricity", 600, 4800),
    ("Tata Power", 700, 5200),
    ("Indane Gas", 850, 1150),
    ("Apollo Pharmacy", 120, 2400),
    ("Reliance Smart", 300, 4500),
    ("DMart", 450, 5200),
    ("BookMyShow", 250, 1400),
    ("Chai Point", 40, 260),
    ("Sharma General Store", 60, 900),
    ("Local Auto Rickshaw", 30, 220),
]
CARD_MERCHANTS = [
    ("AMAZON PAY INDIA", 299, 18000),
    ("FLIPKART INTERNET", 399, 22000),
    ("MYNTRA DESIGNS", 699, 6500),
    ("MAKEMYTRIP", 2500, 38000),
    ("HP PETROL PUMP", 500, 4000),
    ("SHOPPERS STOP", 1200, 9000),
    ("CROMA RETAIL", 1500, 45000),
    ("TAJ HOTELS", 3500, 24000),
    ("NETFLIX.COM", 199, 649),
]
COMPLAINTS = [
    "ATM debited but cash not dispensed",
    "UPI payment failed, amount debited",
    "Cheque book not received",
    "Wrong charges on account",
    "Net banking locked",
    "Address change not updated",
]
SUSPICIOUS_MERCHANTS = [("INTL*GAMESHOP LAGOS", 4999, 18999), ("CRYPTOFX*LTD CYPRUS", 9999, 49999)]


@dataclass
class Bank:
    customers: list = field(default_factory=list)
    accounts: list = field(default_factory=list)
    cards: list = field(default_factory=list)
    transactions: list = field(default_factory=list)
    loans: list = field(default_factory=list)
    tickets: list = field(default_factory=list)


# The ten callers reviewers use. Each one exercises a scenario; phone + date of birth logs in.
DEMO_CALLERS = [
    # name, phone, dob, language, city, note
    ("Aarav Sharma", "+915000000001", "1990-04-12", "en", "Bengaluru", "Everyday customer: balance, recent spends"),
    ("Priya Nair", "+915000000002", "1994-09-03", "en", "Kochi", "Lost her debit card: block it"),
    ("Rohan Gupta", "+915000000003", "1988-01-27", "hinglish", "Delhi", "Charged twice by Swiggy: dispute"),
    ("Meera Iyer", "+915000000004", "1979-11-15", "hi", "Chennai", "Home loan EMI due in 3 days"),
    ("Kabir Singh", "+915000000005", "1992-06-30", "en", "Chandigarh", "Credit card bill due in 2 days"),
    ("Ananya Reddy", "+915000000006", "1996-02-08", "en", "Hyderabad", "Locked after 3 failed checks: human handoff"),
    ("Vikram Joshi", "+915000000007", "1985-12-19", "hinglish", "Pune", "KYC expired: what to do"),
    ("Fatima Khan", "+915000000008", "1991-07-22", "hi", "Lucknow", "Joint savings account with her husband"),
    ("Arjun Mehta", "+915000000009", "1983-03-05", "en", "Mumbai", "Unknown foreign card spends at 3 am"),
    ("Sneha Das", "+915000000010", "1998-10-11", "en", "Kolkata", "Debit card already blocked last week"),
]


def money(x: float) -> Decimal:
    return Decimal(str(round(x, 2)))


class Generator:
    def __init__(self, seed: int, as_of: dt.date):
        self.rng = random.Random(seed)
        self.fake = Faker("en_IN")
        self.fake.seed_instance(seed)
        self.as_of = as_of
        self.bank = Bank()
        self.ids = {"customer": 0, "account": 0, "card": 0, "txn": 0, "loan": 0, "ticket": 0}
        self.used_phones: set[str] = set()
        self.used_account_nos: set[str] = set()

    def next_id(self, kind: str) -> int:
        self.ids[kind] += 1
        return self.ids[kind]

    def at(self, day: dt.date, hour_from: int = 7, hour_to: int = 23) -> dt.datetime:
        return dt.datetime.combine(
            day,
            dt.time(self.rng.randint(hour_from, hour_to - 1), self.rng.randint(0, 59), self.rng.randint(0, 59)),
            IST,
        )

    def ref(self, digits: int = 12) -> str:
        return "".join(str(self.rng.randint(0, 9)) for _ in range(digits))

    def phone(self) -> str:
        while True:
            p = "+915" + self.ref(9)
            if p not in self.used_phones and not p.startswith("+91500000"):  # demo range stays free
                self.used_phones.add(p)
                return p

    def account_no(self) -> str:
        while True:
            n = "5021" + self.ref(10)
            if n not in self.used_account_nos:
                self.used_account_nos.add(n)
                return n

    # --- customers -------------------------------------------------------------------------------------

    def customer(
        self, name, phone, dob, language, city, *, status="active", kyc="verified", note=None, is_demo=False
    ) -> int:
        cid = self.next_id("customer")
        kyc_due = (
            self.as_of - dt.timedelta(days=40)
            if kyc == "expired"
            else self.as_of + dt.timedelta(days=self.rng.randint(60, 900))
        )
        email = name.lower().replace(" ", ".") + f"{cid}@example.com"
        self.bank.customers.append(
            (
                cid,
                f"GB{cid:07d}",
                name,
                phone,
                dob,
                email,
                city,
                language,
                kyc,
                kyc_due,
                status,
                3 if status == "locked" else 0,
                is_demo,
                note,
            )
        )
        return cid

    def random_customer(self) -> int:
        dob = self.fake.date_of_birth(minimum_age=21, maximum_age=72)
        language = self.rng.choices(["en", "hi", "hinglish"], weights=[5, 3, 4])[0]
        status = self.rng.choices(["active", "locked", "deceased"], weights=[96, 3, 1])[0]
        kyc = self.rng.choices(["verified", "expired", "pending"], weights=[88, 9, 3])[0]
        return self.customer(self.fake.name(), self.phone(), dob, language, self.fake.city(), status=status, kyc=kyc)

    # --- products --------------------------------------------------------------------------------------

    def account(self, cid: int, kind: str, monthly_income: int, joint_with: int | None = None) -> int:
        aid = self.next_id("account")
        opened = self.as_of - dt.timedelta(days=self.rng.randint(HISTORY_DAYS + 30, 4000))
        opening = money(self.rng.uniform(5_000, 2.5 * monthly_income))
        balance = opening + self.history(aid, kind, monthly_income)
        if balance < 0:  # keep everyone solvent: a negative savings balance isn't possible
            balance = money(self.rng.uniform(800, 4000))
        self.bank.accounts.append(
            (aid, cid, joint_with, self.account_no(), kind, self.rng.choice(IFSC_BRANCHES), balance, "active", opened)
        )
        return aid

    def history(self, aid: int, kind: str, income: int) -> Decimal:
        """Six months of transactions on one account. Returns the net change."""
        total = Decimal(0)
        start = self.as_of - dt.timedelta(days=HISTORY_DAYS)
        day = start
        while day <= self.as_of:
            if day.day == 1 and kind in ("salary", "savings"):
                employer = self.fake.company().upper()
                total += self.txn(
                    aid,
                    None,
                    self.at(day, 9, 11),
                    income,
                    "NEFT" if kind == "salary" else "IMPS",
                    f"SALARY {employer}" if kind == "salary" else f"IMPS FROM {self.fake.name().upper()}",
                )
            if day.day == 5 and kind != "current":  # rent, SIPs and family transfers
                total += self.txn(
                    aid,
                    None,
                    self.at(day, 8, 12),
                    -income * self.rng.uniform(0.35, 0.6),
                    "NEFT",
                    self.rng.choice(
                        ["NEFT RENT " + self.fake.name().upper(), "SIP MUTUAL FUND", "NEFT TO PARENTS A/C"]
                    ),
                )
            if kind == "current" and self.rng.random() < 0.25:
                total += self.txn(
                    aid,
                    None,
                    self.at(day),
                    self.rng.uniform(5_000, 90_000),
                    "NEFT",
                    f"NEFT FROM {self.fake.company().upper()}",
                )
            for _ in range(self.rng.choices([0, 1, 2, 3], weights=[35, 40, 18, 7])[0]):
                name, low, high = self.rng.choice(UPI_MERCHANTS)
                total += self.txn(aid, None, self.at(day), -self.rng.uniform(low, high), "UPI", f"UPI/{name}")
            if self.rng.random() < 0.06:
                total += self.txn(
                    aid,
                    None,
                    self.at(day),
                    -self.rng.choice([500, 1000, 2000, 3000, 5000]),
                    "ATM",
                    f"ATM WDL {self.fake.city().upper()}",
                )
            if self.rng.random() < 0.04:
                total += self.txn(
                    aid, None, self.at(day), -self.rng.uniform(500, 15_000), "UPI", f"UPI/{self.fake.name()}"
                )
            if day.month in (3, 6, 9, 12) and (day + dt.timedelta(days=1)).day == 1:  # quarter end
                total += self.txn(
                    aid, None, self.at(day, 23, 24), self.rng.uniform(40, 900), "INTEREST", "SAVINGS INTEREST CREDIT"
                )
            if day.day == 15 and day.month in (3, 6, 9, 12):
                total += self.txn(aid, None, self.at(day, 1, 3), -17.70, "CHARGE", "SMS ALERT CHARGES INCL GST")
            day += dt.timedelta(days=1)
        return total

    def txn(self, aid, card_id, when, amount, channel, description, suspicious=False) -> Decimal:
        amt = money(amount)
        self.bank.transactions.append(
            (self.next_id("txn"), aid, card_id, when, amt, channel, description, self.ref(), suspicious)
        )
        return amt

    def debit_card(self, cid: int, aid: int, status="active", blocked_days_ago: int | None = None) -> int:
        card_id = self.next_id("card")
        blocked_at = (
            dt.datetime.combine(self.as_of - dt.timedelta(days=blocked_days_ago), dt.time(19, 42), IST)
            if blocked_days_ago
            else None
        )
        self.bank.cards.append(
            (
                card_id,
                cid,
                aid,
                "debit",
                self.rng.choice(["RuPay", "Visa"]),
                f"{self.rng.randint(0, 9999):04d}",
                status,
                self.expiry(),
                "lost" if blocked_at else None,
                blocked_at,
                None,
                None,
                None,
                None,
                None,
            )
        )
        return card_id

    def credit_card(self, cid: int, limit: int, due_in_days: int | None = None, suspicious=False) -> int:
        card_id = self.next_id("card")
        statement = self.as_of.replace(day=1) - dt.timedelta(days=self.rng.randint(1, 10))
        due = (
            self.as_of + dt.timedelta(days=due_in_days)
            if due_in_days is not None
            else statement + dt.timedelta(days=20)
        )
        statement = due - dt.timedelta(days=20)  # the random draw above stays, so the seed's rng stream is unchanged
        spent = Decimal(0)
        for _ in range(self.rng.randint(6, 30)):
            name, low, high = self.rng.choice(CARD_MERCHANTS)
            day = self.as_of - dt.timedelta(days=self.rng.randint(0, 60))
            spent -= self.txn(None, card_id, self.at(day), -self.rng.uniform(low, min(high, limit / 4)), "CARD", name)
        if suspicious:
            for days_ago in (1, 1, 2):
                name, low, high = self.rng.choice(SUSPICIOUS_MERCHANTS)
                when = self.at(self.as_of - dt.timedelta(days=days_ago), 2, 4)
                spent -= self.txn(None, card_id, when, -self.rng.uniform(low, high), "CARD", name, suspicious=True)
        outstanding = min(spent, Decimal(limit))
        self.bank.cards.append(
            (
                card_id,
                cid,
                None,
                "credit",
                self.rng.choice(["Visa", "Mastercard", "RuPay"]),
                f"{self.rng.randint(0, 9999):04d}",
                "active",
                self.expiry(),
                None,
                None,
                money(limit),
                outstanding,
                statement,
                due,
                money(max(float(outstanding) * 0.05, 200)),
            )
        )
        return card_id

    def expiry(self) -> dt.date:
        return dt.date(self.as_of.year + self.rng.randint(1, 5), self.rng.randint(1, 12), 28)

    def loan(self, cid: int, kind: str, due_in_days: int | None = None, overdue: int = 0) -> int:
        lid = self.next_id("loan")
        principal = {
            "home": (2_500_000, 9_000_000),
            "car": (400_000, 1_500_000),
            "personal": (100_000, 800_000),
            "education": (300_000, 2_000_000),
        }[kind]
        p = self.rng.uniform(*principal)
        rate = {"home": 8.5, "car": 9.2, "personal": 12.9, "education": 10.1}[kind] + self.rng.uniform(-0.4, 0.6)
        emi = p * 0.012 if kind == "home" else p * 0.025
        due = self.as_of + dt.timedelta(days=due_in_days if due_in_days is not None else self.rng.randint(1, 30))
        self.bank.loans.append(
            (
                lid,
                cid,
                kind,
                f"GBL{lid:08d}",
                money(p),
                money(p * self.rng.uniform(0.3, 0.95)),
                money(rate),
                money(emi),
                due,
                overdue,
                "active",
            )
        )
        return lid

    def ticket(self, cid: int, kind: str, summary: str, txn_id: int | None, days_ago: int, status="open"):
        tid = self.next_id("ticket")
        created = dt.datetime.combine(self.as_of - dt.timedelta(days=days_ago), dt.time(11, 5), IST)
        self.bank.tickets.append(
            (
                tid,
                f"GBT-{created:%y%m}-{tid:06d}",
                cid,
                kind,
                txn_id,
                summary,
                status,
                created,
                created + dt.timedelta(days=7 if kind in ("dispute", "complaint") else 3),
            )
        )

    # --- the bank --------------------------------------------------------------------------------------

    def build(self, n_customers: int = 200) -> Bank:
        self.demo_callers()
        while self.ids["customer"] < n_customers:
            cid = self.random_customer()
            income = self.rng.choice([28_000, 45_000, 70_000, 120_000, 250_000])
            aid = self.account(cid, self.rng.choices(["savings", "salary", "current"], weights=[6, 4, 1])[0], income)
            self.debit_card(cid, aid, status=self.rng.choices(["active", "blocked", "expired"], weights=[90, 6, 4])[0])
            if self.rng.random() < 0.4:
                self.credit_card(cid, self.rng.choice([50_000, 100_000, 200_000, 500_000]))
            if self.rng.random() < 0.12:
                self.ticket(cid, "complaint", self.rng.choice(COMPLAINTS), None, self.rng.randint(8, 150), "resolved")
            if self.rng.random() < 0.3:
                self.loan(
                    cid,
                    self.rng.choice(["home", "car", "personal", "education"]),
                    overdue=self.rng.choices([0, 1, 2], weights=[90, 8, 2])[0],
                )
        return self.bank

    def demo_callers(self) -> None:
        c = {}
        for name, phone, dob, lang, city, note in DEMO_CALLERS:
            status = "locked" if name == "Ananya Reddy" else "active"
            kyc = "expired" if name == "Vikram Joshi" else "verified"
            c[name] = self.customer(
                name, phone, dt.date.fromisoformat(dob), lang, city, status=status, kyc=kyc, note=note, is_demo=True
            )
            self.used_phones.add(phone)

        a = self.account(c["Aarav Sharma"], "salary", 95_000)
        self.debit_card(c["Aarav Sharma"], a)
        self.credit_card(c["Aarav Sharma"], 150_000)

        a = self.account(c["Priya Nair"], "savings", 60_000)
        self.debit_card(c["Priya Nair"], a)

        a = self.account(c["Rohan Gupta"], "salary", 80_000)
        self.debit_card(c["Rohan Gupta"], a)
        when = self.at(self.as_of - dt.timedelta(days=2), 20, 21)
        for _ in range(2):  # the duplicate charge: same merchant, amount and minute
            self.txn(a, None, when, -642.00, "UPI", "UPI/Swiggy")

        a = self.account(c["Meera Iyer"], "savings", 110_000)
        self.debit_card(c["Meera Iyer"], a)
        self.loan(c["Meera Iyer"], "home", due_in_days=3)

        a = self.account(c["Kabir Singh"], "salary", 130_000)
        self.debit_card(c["Kabir Singh"], a)
        self.credit_card(c["Kabir Singh"], 300_000, due_in_days=2)

        a = self.account(c["Ananya Reddy"], "savings", 50_000)
        self.debit_card(c["Ananya Reddy"], a)

        a = self.account(c["Vikram Joshi"], "current", 150_000)
        self.debit_card(c["Vikram Joshi"], a)

        husband = self.customer("Imran Khan", self.phone(), dt.date(1988, 3, 14), "hi", "Lucknow")
        a = self.account(c["Fatima Khan"], "savings", 70_000, joint_with=husband)
        self.debit_card(c["Fatima Khan"], a)

        a = self.account(c["Arjun Mehta"], "salary", 200_000)
        self.debit_card(c["Arjun Mehta"], a)
        self.credit_card(c["Arjun Mehta"], 400_000, suspicious=True)

        a = self.account(c["Sneha Das"], "savings", 40_000)
        self.debit_card(c["Sneha Das"], a, status="blocked", blocked_days_ago=6)
        self.ticket(
            c["Sneha Das"],
            "complaint",
            "Debit card reported lost; replacement card requested",
            None,
            days_ago=6,
            status="in_progress",
        )


INSERTS = {
    "customers": "id, customer_ref, full_name, phone, dob, email, city, language, kyc_status, kyc_due_on, status, "
    "failed_auth, is_demo, demo_note",
    "accounts": "id, customer_id, joint_holder_id, account_no, kind, ifsc, balance, status, opened_on",
    "cards": "id, customer_id, account_id, kind, network, last4, status, expires_on, blocked_reason, blocked_at, "
    "credit_limit, outstanding, statement_date, due_date, min_due",
    "transactions": "id, account_id, card_id, posted_at, amount, channel, description, reference, suspicious",
    "loans": "id, customer_id, kind, loan_no, principal, outstanding, rate_pct, emi, next_due_on, overdue_emis, status",
    "tickets": "id, ticket_no, customer_id, kind, transaction_id, summary, status, created_at, due_by",
}


def load(conninfo: str, bank: Bank) -> dict[str, int]:
    import psycopg

    schema = (Path(__file__).parent / "schema.sql").read_text()
    counts = {}
    with psycopg.connect(conninfo) as conn:
        conn.execute(schema)
        for table, columns in INSERTS.items():
            rows = getattr(bank, table)
            with conn.cursor().copy(f"COPY {table} ({columns}) FROM STDIN") as copy:  # noqa: S608 - fixed names
                for row in rows:
                    copy.write_row(row)
            counts[table] = len(rows)
            # COPY with explicit ids leaves the serial sequence at 1; move it past the seeded rows
            conn.execute(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), {max(len(rows), 1)})")  # noqa: S608
    return counts


def main() -> None:
    refuse_example_secrets()
    seed = int(os.environ.get("SEED", "42"))
    as_of = (
        dt.date.fromisoformat(os.environ["SEED_AS_OF"]) if os.environ.get("SEED_AS_OF") else dt.datetime.now(IST).date()
    )
    bank = Generator(seed, as_of).build()
    counts = load(os.environ["DATABASE_URL"], bank)
    print(f"Gyaan Bank seeded (seed={seed}, as_of={as_of}): " + ", ".join(f"{n} {t}" for t, n in counts.items()))


if __name__ == "__main__":
    main()
