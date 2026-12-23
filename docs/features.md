# Stowline feature checklist

How Stowline 2.0 compares with what established inventory, warehouse and order systems offer (Odoo, NetSuite,
Zoho Inventory, Fishbowl, SAP EWM) and with the GS1 standards for barcodes and identification.

✓ = in this version · ◐ = partly · ○ = not in this version

## Inventory and warehouse

| Feature | Status | Notes |
|---|---|---|
| Multiple warehouses | ✓ | Code, address, GS1 GLN; people can be limited to some warehouses |
| Bin locations with zones, use (receiving, storage, picking, packing, shipping, quarantine) and pick order | ✓ | Bulk-create a grid of bins; print bin labels |
| Double-entry stock ledger | ✓ | Every move goes from a location to a location. Suppliers, customers, adjustment, scrap and in-transit are virtual locations |
| Moves never edited or deleted | ✓ | Corrections are new moves; posted operations are read-only |
| Receiving against purchase orders, with ASN or delivery note reference | ✓ | Partial receipts, over-delivery tolerance, lots, expiry, serials |
| Receiving without an order | ✓ | |
| Put-away and transfers between bins | ✓ | |
| Transfers between warehouses through In transit | ✓ | Send, then receive at the other end |
| Goods issue to customers, scrap | ✓ | Picks first-expiring-first, with a pick preview |
| Adjustments with reason codes | ✓ | |
| No negative stock, safe with many users | ✓ | Row locks |
| Reservations for sales orders, available vs reserved | ✓ | FEFO/FIFO, back orders, re-reserve; expired lots are never picked for customers |
| Undo picking, cancel a picked order or a wave | ✓ | Goods go back to their bins, with a list of what to carry where |
| Stock card with running balance | ✓ | |
| Units of measure (UN/ECE Rec. 20) and packagings with conversions | ✓ | Each packaging can carry its own GTIN |
| Lot / batch and serial number tracking | ✓ | |
| Expiry dates, shelf life, FEFO; FIFO by arrival | ✓ | |
| Quarantine / quality hold | ✓ | Never picked automatically; returns can go to quarantine |
| Reorder point and per-warehouse min/max, low-stock list | ✓ | Also a `stock.low` webhook |
| Count sessions: full, by zone, by ABC class (cycle counting) | ✓ | Blind counts, review, post differences as one adjustment, count sheet PDF |
| Pick lists, per order and as waves (batch picking) | ✓ | Sorted by pick sequence; PDF |
| Packing into cartons and pallets with SSCC | ✓ | Weight and size per package |
| GS1-128 shipping labels (4 × 6 in) | ✓ | |
| Returns (RMA) from customers and to suppliers | ✓ | Back to stock, quarantine or scrap; credit note link |
| Zone-to-zone or cluster picking with handheld screens | ○ | Pick lists and waves cover batch picking |

## Purchasing

| Feature | Status | Notes |
|---|---|---|
| Suppliers with currency, terms, lead time, Incoterm, tax | ✓ | |
| Purchase orders with lines in packagings, discounts, tax, currency | ✓ | |
| Approval above a limit | ✓ | Admin approves or sends back |
| Send-ready PO PDF, mark as sent | ✓ | Stowline doesn't email it; download and send it yourself |
| Partial receipts, close short | ✓ | |
| Supplier bills from the order, three-way match (order, receipt, bill) | ✓ | Quantity and price tolerances; differences put the bill on hold until an admin accepts them |
| Landed cost (freight, duties) spread over received goods | ✓ | By value, quantity or weight; updates average cost and FIFO layers |
| Payments to suppliers, payables aging | ✓ | |
| Supplier price lists and automatic reorder POs | ○ | The low-stock list suggests quantities |

## Sales, shipping and invoicing

| Feature | Status | Notes |
|---|---|---|
| Customers with credit limit, terms, tax, addresses | ✓ | Credit check on confirming an order; admin can override |
| Sales orders with reservations and back orders | ✓ | |
| Shipments with carrier, service, tracking number and tracking link | ✓ | Status: ready, shipped, in transit, delivered (with receiver), failed, returned |
| Delivery slip (packing list) and delivery receipt with signature lines | ✓ | Per shipment, PDF |
| Invoices from shipments, from orders, or typed in; partial invoicing | ✓ | |
| Gap-free invoice numbering, per series, yearly restart | ✓ | Number given on posting from a locked counter; posted invoices can't change |
| Credit notes, full or partial, set against the invoice | ✓ | Never more than was invoiced |
| Customer payments with automatic allocation, receivables aging | ✓ | Use what is left of a payment later; void a wrong payment |
| Tax invoice layout: seller and buyer tax IDs, tax summary per rate, exemption and reverse-charge notes, bank details | ✓ | |
| Certified e-invoicing (BIR, Peppol/EU, GST IRN, ZATCA, CFDI, SDI) | ○ | Not certified anywhere; see the README |
| Live carrier rates and label APIs | ○ | Tracking links per carrier; labels are GS1-128 SSCC |

## Costing, money and international

| Feature | Status | Notes |
|---|---|---|
| FIFO and weighted average costing, per product | ✓ | |
| Stock valuation, per warehouse | ✓ | |
| Base currency plus any number of currencies with rates | ✓ | Each document keeps its own rate |
| Taxes: standard, reduced, zero-rated, exempt, reverse charge; inclusive or exclusive prices | ✓ | Defaults per side, per product, per partner |
| Country presets at setup: formats, tax names, tax ID label, rates | ✓ | About 20 countries; "Other" for the rest |
| Number and date formats | ✓ | |
| Incoterms 2020 on POs, orders and shipments | ✓ | |
| Costs and purchase prices hidden from roles that don't need them | ✓ | |
| General ledger and accounting | ○ | Export invoices, bills and payments to your accounting system with the API or CSV |

## GS1 and barcodes

| Feature | Status | Notes |
|---|---|---|
| GTIN-8, -12, -13, -14 with check digits | ✓ | Stored as 14 digits |
| GTIN per packaging level | ✓ | |
| GS1-128 and GS1 DataMatrix element strings | ✓ | Printed and raw forms; common AIs |
| Barcode scanning in the browser | ✓ | Keyboard-wedge scanners |
| GLN for warehouses | ✓ | |
| SSCC generated from the GS1 company prefix | ✓ | |
| Code 128 / GS1-128 printing: shipping, bin and product labels | ✓ | Checked against an independent encoder |

## Platform

| Feature | Status | Notes |
|---|---|---|
| Roles: admin, warehouse, purchasing, sales/dispatch, read-only | ✓ | Checked on the server |
| Session cookies with CSRF protection, Argon2 passwords, sign-in slow-down | ✓ | |
| Audit log with before/after values | ✓ | |
| One shared, brandable document layout (logo, colour, footer) | ✓ | A4 or Letter by country |
| CSV import: products, partners, locations, opening stock | ✓ | Check first; all or nothing |
| CSV export: lists and reports | ✓ | |
| Reports: movements, slow movers, turnover, stock ageing, ABC, sales, purchases | ✓ | |
| REST API with OpenAPI docs, API keys per role | ✓ | |
| Webhooks with HMAC signatures and retries | ✓ | 13 events; send a failed one again |
| Works on phones | ✓ | Slide-in menu, lists as cards |
| One-command install with Docker, migrations, backups | ✓ | |
| Email sending (POs, invoices) | ○ | Download the PDF and send it |
| Single sign-on, two-factor sign-in | ○ | |

## Data model

- **Settings and setup**: app_settings (company, tax ID, formats, branding, rules), currencies, taxes,
  doc_series (numbering), carriers
- **People and access**: users (with warehouse limits), user_sessions, api_keys, audit_events
- **Catalogue**: categories, uoms, products (with sales and purchase tax), packagings, reorder_rules
- **Places**: warehouses, locations
- **Stock**: lots, stock_operations, stock_moves (with links to PO and SO lines), stock_quants, cost_layers,
  reservations
- **Partners**: partners (customer and/or supplier)
- **Purchasing**: purchase_orders and lines, supplier_bills and lines, landed_costs
- **Sales**: sales_orders and lines, pick_waves, shipments, packages, package_lines
- **Money**: invoices and lines (invoices and credit notes), payments, payment_allocations
- **Returns and counts**: returns and lines, stock_counts and lines
- **Integrations**: webhooks, webhook_deliveries
