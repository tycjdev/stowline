# <img src="frontend/favicon.svg" width="36" alt=""> Stowline

Logistics, inventory and the paperwork around them, for companies that keep physical goods in one or more
warehouses. Stowline tracks every product, bin, lot and serial number through a stock ledger that is never
edited, and runs the documents around it: purchase orders with approval and three-way match, supplier bills,
sales orders with reservations, wave picking, packing into SSCC-labelled packages, shipments with tracking
and proof of delivery, invoices and credit notes with gap-free numbering, payments, aging, returns and
cycle counts. It works in any country: you pick the country, base currency and taxes when you set it up.

![The Stowline dashboard: stock value, goods in and out, and what is waiting](docs/img/home.jpg)

**New here?** [Watch the setup guide](https://youtu.be/4_OI-DCFsVg) or [read it](https://tycj.dev/blog/stowline-warehouse-app-guide/).

| | |
| --- | --- |
| ![A supplier bill on hold because the price doesn't match the order](docs/img/bill.jpg) | ![A pick list for two orders, in walking order](docs/img/wave.jpg) |

[docs/features.md](docs/features.md) has the full checklist against industry practice and GS1.

> **Tax and e-invoicing compliance.** Stowline prints tax invoices with your tax ID, tax rates and gap-free
> numbers, but it is **not certified or accredited by any tax authority**. It does not connect to e-invoicing
> or real-time reporting systems such as the Philippine BIR (it is not a BIR-accredited CAS, and its invoices
> are not BIR-registered official receipts or invoices), EU e-invoicing and Peppol, India GST e-invoicing
> (IRN), Saudi ZATCA, Mexico CFDI or Italy SDI. Where your country requires a registered or certified system,
> use Stowline's documents as internal and commercial records and issue the legal invoice from a certified
> system, or check with your accountant. Tax rates set up at the start are a starting point; check them.

## Run it (one command)

You need Docker with Compose.

```sh
git clone https://github.com/tycjdev/stowline.git && cd stowline
cp .env.example .env        # then set STOWLINE_DB_PASSWORD to a long random value
docker compose up -d --build
```

Open http://localhost:8080. The first start with the demo takes about a minute while the demo data loads.

With `STOWLINE_DEMO=true` (the default in `.env.example`) the first start adds a demo distributor,
TYCJdev (set up for the United States: dollars, sales tax, EIN), with warehouses in Columbus, Reno and
Savannah, 23 products (groceries with lots and expiry dates, hardware, electrical, serialised
equipment), four months of stock history, and current business: purchase orders in every state (one waiting
for approval, one in euros with a bill on hold for a price difference), sales orders being
picked, packed and shipped, a pick wave, invoices paid, unpaid and overdue, a credit note, a customer return
and a blind cycle count in progress. Everything in the demo is made up. These accounts come with it:

| Role | Email | Password |
|---|---|---|
| Admin | admin@demo.stowline | Stowline-admin-1 |
| Warehouse staff | warehouse@demo.stowline | Stowline-warehouse-1 |
| Purchasing | purchasing@demo.stowline | Stowline-purchasing-1 |
| Sales / dispatch | sales@demo.stowline | Stowline-sales-1 |
| Read-only | viewer@demo.stowline | Stowline-viewer-1 |

The sign-in page has a button for each of them while the demo company is loaded.

These passwords are public, so Stowline only answers on this computer until you change `STOWLINE_BIND` in `.env`.
Turn the demo off before you let other people in.

For real use, set `STOWLINE_DEMO=false` before the first start. The first visit then asks for your company
name, **country**, base currency and tax ID, and the first admin account. The country sets the number and date
formats, what the tax and the tax ID are called (VAT and VAT number, GST and GSTIN or ABN, sales tax and EIN,
USt and USt-IdNr., TIN…), whether prices include tax, and a starting set of tax rates. About 20 countries have
presets; "Other" starts with no taxes. Everything can be changed later in Settings. If you already started
with the demo, remove its data with `docker compose down -v` and start again.

## Who can do what

| | Admin | Warehouse | Purchasing | Sales | Read-only |
|---|---|---|---|---|---|
| See stock, products, ledger, lots, orders, shipments | yes | yes | yes | yes | yes |
| See costs, purchase prices and stock value | yes | no | yes | no | yes |
| See invoices, bills, payments, aging | yes | no | yes | yes | yes |
| Products, CSV import | yes | no | yes | no | no |
| Customers and suppliers | yes | no | yes | yes | no |
| Warehouses and bins | yes | yes | no | no | no |
| Purchase orders, supplier bills, paying suppliers | yes | no | yes | no | no |
| Approve purchase orders over the limit, accept bill differences | yes | no | no | no | no |
| Receive goods | yes | yes | yes | no | no |
| Move, adjust, count, scrap stock | yes | yes | no | no | no |
| Sales orders, invoices, credit notes, customer payments | yes | no | no | yes | no |
| Pick, pack, waves | yes | yes | no | no | no |
| Ship and update deliveries | yes | yes | no | yes | no |
| Returns | yes | yes | yes | yes | no |
| People, settings, API keys and webhooks | yes | no | no | no | no |
| Audit log | yes | no | no | no | yes |

The server checks the role on every request, so hiding a button is not the only protection. People who can't
see costs never receive them from the server. An admin can also limit a person to some warehouses.

## How the work flows

**Buying.** Create a purchase order (supplier, warehouse, lines in pieces or packagings, prices, tax,
currency and rate, Incoterm). Orders above the approval limit wait for an admin. Download the PO as a PDF to
send, mark it sent, then **Receive goods** against it: partial deliveries, lots, expiry, serial numbers, and a
tolerance for over-delivery. Enter the supplier's bill from the order and post it: Stowline does the
**three-way match** (ordered, received, billed, with quantity and price tolerances) and holds a bill that
differs until an admin accepts it. Record the payment. Freight and duties can be added to a receipt as a
**landed cost**, which updates the cost of the goods.

**Selling.** Create a sales order. Confirming it checks the customer's credit limit and **reserves** stock
first-expiring-first (FEFO, then FIFO); what can't be reserved shows as a back order. Pick one order, or
group orders into a **pick wave** with one pick list sorted by walking order. **Pack and ship** puts the picked
goods into cartons, pallets or bags, each with an **SSCC**, and prints **GS1-128 shipping labels**, the **delivery slip**
(packing list) and the **delivery receipt** with lines for the receiver's name, signature and date. Update the
shipment as it goes: shipped, in transit, delivered (with who received it), failed or returned.

Until something has shipped you can **undo the picking** or **cancel the order**: the goods go back to the bins they
came from, and Stowline lists what to carry where. Expired lots are never picked for a customer.

**Invoicing.** Invoice what shipped (or the whole order up front, or one shipment). Drafts get no number;
posting gives the next number in an **unbroken sequence** per series (numbers can't be reused or go
backwards). Correct a posted invoice with a **credit note** for all or some lines; it is set against the
invoice automatically, and can never add up to more than was invoiced. Record payments (they settle the oldest open invoices first unless you pick). What is left of a payment can be used on a later
invoice, and a wrong payment can be **voided**, which opens its invoices again. Watch **receivables and payables aging**. Invoices print as a **tax invoice** with your tax ID, the customer's
tax ID, a tax summary per rate, notes for exempt, zero-rated and reverse-charge lines, bank details and terms.

**Returns and counts.** A customer return (RMA) books goods back to stock, to quarantine or to scrap; a return
to a supplier takes them out. You can't return more than was shipped or received. A **stock count** covers a whole warehouse, one zone, or ABC class A, B or C
products (cycle counting). Counts can be **blind**, so counters don't see what the system expects. Differences
post as one adjustment after review. Print a count sheet to count on paper.

**Warehouse to warehouse.** Send stock to another warehouse **via In transit**, then receive it at the other
end; it shows as in transit in between.

### Documents

Every document has a PDF in one shared layout with your logo, brand colour, company and legal name, address,
tax ID, footer and page numbers, in your number and date format, on A4 (Letter in the US, Canada, Mexico and
the Philippines): purchase order, invoice and credit note, delivery slip, delivery receipt, pick list, count
sheet, 4 × 6 inch shipping labels, and A4 label sheets for bins and products. Drafts print with a DRAFT mark.

### Scanning

Any USB or Bluetooth barcode scanner that types like a keyboard works. Scan into the bar at the top of every
page to open a product, bin or lot. Scan into the scan box of a stock form to add lines: a GS1-128 or GS1
DataMatrix label fills in the product, packaging, lot or serial, expiry date and count. Everything also works on a
phone: the menu slides in and lists turn into cards. Bin barcodes are
`WAREHOUSE-CODE`, for example `CMH-A-01-02-1`, and print from the warehouse page.

## International

- **Currencies**: one base currency for costs, stock value and reports; any number of other currencies with
  exchange rates. Each order, invoice and bill keeps the rate it was made with.
- **Taxes**: any number of rates; kinds standard, reduced, zero-rated, exempt and reverse charge; defaults for
  sales and purchases; per product and per customer or supplier; prices entered with or without tax.
- **Numbering**: each document type has its own series with prefix, digits and an optional yearly restart
  (`INV-{YYYY}-00001`).
- **Formats**: number format by locale, date format, and the country's names for tax and tax ID.
- **Incoterms 2020** on purchase orders, sales orders and shipments, with the named place.

## Connecting other systems

- **API**: everything the pages do goes through a JSON API documented at http://localhost:8080/api/docs.
  For scripts and other systems, create an **API key** in API and webhooks and send it as
  `Authorization: Bearer sl_…`. A key acts with the permissions of the role you give it. (The pages sign in
  with a cookie and send the `csrf` value as the `X-CSRF-Token` header.)
- **Webhooks**: Stowline posts JSON to your URL when orders, receipts, shipments, invoices, payments, returns
  and counts change. Each delivery is signed with HMAC-SHA256 in the `X-Stowline-Signature` header, and
  failed deliveries are retried with a growing wait or sent again by hand. Set `STOWLINE_WEBHOOKS=off` to stop sending.
- **CSV import**: products, customers and suppliers, locations and opening stock, with templates. Check a
  file first; an import is all or nothing. **CSV export** from every list and report.

## Your data

The database lives in the `db-data` Docker volume. Back it up regularly:

```sh
docker compose exec db pg_dump -U stowline -Fc stowline > stowline-$(date +%F).dump
```

Restore into an empty database with `pg_restore`. Database changes between versions are applied
automatically when the app starts. Version 1.0 data is upgraded in place; its currency becomes the base
currency.

## Settings worth knowing

| Setting | Where | What it does |
|---|---|---|
| Company, legal name, address, tax ID, logo, colour, footer, bank details | Settings › Company and documents | Printed on every document |
| Taxes, currencies, numbering, carriers | Settings tabs | See International above |
| PO approval limit, bill match tolerances | Settings › Rules | Three-way match and approvals |
| Costing for new products, expiry warning, GS1 company prefix | Settings › Rules | The prefix is used for SSCCs |
| `STOWLINE_COOKIE_SECURE=true` | `.env` | Turn on when you serve Stowline over HTTPS |
| `STOWLINE_BIND` | `.env` | Who can open it: `127.0.0.1` (the default) is this computer only, `0.0.0.0` is your whole network |
| `STOWLINE_TRUSTED_PROXIES` | `.env` | Address of your HTTPS proxy, so the audit log shows people's real addresses |
| `STOWLINE_PORT`, `STOWLINE_WORKERS`, `STOWLINE_WEBHOOKS` | `.env` | Port, web processes, webhook sending |

## Development

```sh
cd backend
pip install -e '.[dev]'
export STOWLINE_DATABASE_URL=postgresql+psycopg://stowline:stowline@localhost:5432/stowline
alembic upgrade head && python -m stowline.demo
STOWLINE_STATIC_DIR=../frontend uvicorn stowline.main:app --reload --port 8080
```

Server tests need a Postgres database they may wipe (default `stowline_test`, override with
`STOWLINE_TEST_DATABASE_URL`): `python -m pytest`. The web pages are plain JavaScript modules with no build
step. `tests-e2e/` has two walk-throughs that drive the real pages in a simulated browser (jsdom) against a
running server: `walk.mjs` on the demo data and `setup.mjs` on an empty database. Bundle the pages first with
`npx esbuild frontend/js/main.js --bundle --format=iife --outfile=tests-e2e/bundle.js`.

## Licence

Stowline is free to use and change under the [MIT licence](LICENSE).
