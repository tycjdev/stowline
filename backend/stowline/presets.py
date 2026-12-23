"""Starting points for the setup step: currency, tax names and rates, tax ID label and formats per country.

These are suggestions to save typing, not tax advice. Rates change; check them with your accountant or tax
authority and edit them under Settings > Taxes. Nothing here is applied unless chosen at setup.
"""

# code: (name, decimals)
CURRENCIES = {
    "AED": ("UAE dirham", 2), "AUD": ("Australian dollar", 2), "BDT": ("Bangladeshi taka", 2),
    "BHD": ("Bahraini dinar", 3), "BRL": ("Brazilian real", 2), "CAD": ("Canadian dollar", 2),
    "CHF": ("Swiss franc", 2), "CLP": ("Chilean peso", 0), "CNY": ("Chinese yuan", 2), "COP": ("Colombian peso", 2),
    "CZK": ("Czech koruna", 2), "DKK": ("Danish krone", 2), "EGP": ("Egyptian pound", 2), "EUR": ("Euro", 2),
    "GBP": ("Pound sterling", 2), "HKD": ("Hong Kong dollar", 2), "HUF": ("Hungarian forint", 2),
    "IDR": ("Indonesian rupiah", 2), "ILS": ("Israeli new shekel", 2), "INR": ("Indian rupee", 2),
    "JPY": ("Japanese yen", 0), "KES": ("Kenyan shilling", 2), "KRW": ("South Korean won", 0),
    "KWD": ("Kuwaiti dinar", 3), "LKR": ("Sri Lankan rupee", 2), "MXN": ("Mexican peso", 2),
    "MYR": ("Malaysian ringgit", 2), "NGN": ("Nigerian naira", 2), "NOK": ("Norwegian krone", 2),
    "NZD": ("New Zealand dollar", 2), "PEN": ("Peruvian sol", 2), "PHP": ("Philippine peso", 2),
    "PKR": ("Pakistani rupee", 2), "PLN": ("Polish złoty", 2), "QAR": ("Qatari riyal", 2), "RON": ("Romanian leu", 2),
    "SAR": ("Saudi riyal", 2), "SEK": ("Swedish krona", 2), "SGD": ("Singapore dollar", 2), "THB": ("Thai baht", 2),
    "TRY": ("Turkish lira", 2), "TWD": ("New Taiwan dollar", 2), "USD": ("US dollar", 2), "VND": ("Vietnamese đồng", 0),
    "ZAR": ("South African rand", 2),
}

RC = "Reverse charge: the customer accounts for the tax."
EXPORT = "Zero-rated export."
EXEMPT = "Exempt from tax."

# country: (name, currency, locale, date format, tax label, tax ID label, prices include tax, taxes)
# taxes: (name, rate, kind, default for sales, default for purchases, note)
COUNTRIES = {
    "AE": ("United Arab Emirates", "AED", "en-AE", "DD/MM/YYYY", "VAT", "TRN", False,
           [("VAT 5%", 5, "standard", True, True, None), ("Zero-rated 0%", 0, "zero", False, False, EXPORT),
            ("Exempt", 0, "exempt", False, False, EXEMPT)]),
    "AU": ("Australia", "AUD", "en-AU", "DD/MM/YYYY", "GST", "ABN", True,
           [("GST 10%", 10, "standard", True, True, None), ("GST-free", 0, "zero", False, False, "GST-free supply."),
            ("Input taxed", 0, "exempt", False, False, "Input-taxed supply.")]),
    "CA": ("Canada", "CAD", "en-CA", "YYYY-MM-DD", "GST/HST", "Business number", False,
           [("GST 5%", 5, "standard", True, True, None), ("Zero-rated", 0, "zero", False, False, EXPORT),
            ("Exempt", 0, "exempt", False, False, EXEMPT)]),
    "CN": ("China", "CNY", "zh-CN", "YYYY-MM-DD", "VAT", "Tax ID", False,
           [("VAT 13%", 13, "standard", True, True, None), ("VAT 9%", 9, "reduced", False, False, None),
            ("VAT 6%", 6, "reduced", False, False, None), ("Zero-rated", 0, "zero", False, False, EXPORT)]),
    "DE": ("Germany", "EUR", "de-DE", "DD.MM.YYYY", "USt", "USt-IdNr.", False,
           [("USt 19%", 19, "standard", True, True, None), ("USt 7%", 7, "reduced", False, False, None),
            ("Steuerfrei", 0, "exempt", False, False, "Steuerfreie Lieferung."),
            ("Reverse charge", 0, "reverse_charge", False, False, "Steuerschuldnerschaft des Leistungsempfängers. " + RC)]),
    "ES": ("Spain", "EUR", "es-ES", "DD/MM/YYYY", "IVA", "NIF", False,
           [("IVA 21%", 21, "standard", True, True, None), ("IVA 10%", 10, "reduced", False, False, None),
            ("IVA 4%", 4, "reduced", False, False, None), ("Reverse charge", 0, "reverse_charge", False, False, "Inversión del sujeto pasivo. " + RC)]),
    "FR": ("France", "EUR", "fr-FR", "DD/MM/YYYY", "TVA", "N° TVA", False,
           [("TVA 20%", 20, "standard", True, True, None), ("TVA 10%", 10, "reduced", False, False, None),
            ("TVA 5,5%", 5.5, "reduced", False, False, None),
            ("Autoliquidation", 0, "reverse_charge", False, False, "Autoliquidation. " + RC)]),
    "GB": ("United Kingdom", "GBP", "en-GB", "DD/MM/YYYY", "VAT", "VAT number", False,
           [("VAT 20%", 20, "standard", True, True, None), ("VAT 5%", 5, "reduced", False, False, None),
            ("Zero-rated", 0, "zero", False, False, None), ("Exempt", 0, "exempt", False, False, EXEMPT),
            ("Reverse charge", 0, "reverse_charge", False, False, RC)]),
    "HK": ("Hong Kong", "HKD", "en-HK", "DD/MM/YYYY", "Tax", "BR number", False, []),
    "IN": ("India", "INR", "en-IN", "DD/MM/YYYY", "GST", "GSTIN", False,
           [("GST 18%", 18, "standard", True, True, None), ("GST 12%", 12, "reduced", False, False, None),
            ("GST 5%", 5, "reduced", False, False, None), ("GST 28%", 28, "standard", False, False, None),
            ("Zero-rated (LUT)", 0, "zero", False, False, "Supply meant for export under LUT without payment of IGST."),
            ("Exempt", 0, "exempt", False, False, EXEMPT)]),
    "IT": ("Italy", "EUR", "it-IT", "DD/MM/YYYY", "IVA", "Partita IVA", False,
           [("IVA 22%", 22, "standard", True, True, None), ("IVA 10%", 10, "reduced", False, False, None),
            ("IVA 4%", 4, "reduced", False, False, None), ("Reverse charge", 0, "reverse_charge", False, False, "Inversione contabile. " + RC)]),
    "JP": ("Japan", "JPY", "ja-JP", "YYYY-MM-DD", "Consumption tax", "Registration number", True,
           [("Consumption tax 10%", 10, "standard", True, True, None), ("Consumption tax 8% (reduced)", 8, "reduced", False, False, None),
            ("Tax-free export", 0, "zero", False, False, EXPORT)]),
    "MY": ("Malaysia", "MYR", "en-MY", "DD/MM/YYYY", "SST", "SST number", False,
           [("Sales tax 10%", 10, "standard", True, True, None), ("Sales tax 5%", 5, "reduced", False, False, None),
            ("Exempt", 0, "exempt", False, False, EXEMPT)]),
    "NL": ("Netherlands", "EUR", "nl-NL", "DD-MM-YYYY", "BTW", "Btw-id", False,
           [("BTW 21%", 21, "standard", True, True, None), ("BTW 9%", 9, "reduced", False, False, None),
            ("Verlegd", 0, "reverse_charge", False, False, "BTW verlegd. " + RC)]),
    "NZ": ("New Zealand", "NZD", "en-NZ", "DD/MM/YYYY", "GST", "GST number", True,
           [("GST 15%", 15, "standard", True, True, None), ("Zero-rated", 0, "zero", False, False, EXPORT),
            ("Exempt", 0, "exempt", False, False, EXEMPT)]),
    "PH": ("Philippines", "PHP", "en-PH", "MM/DD/YYYY", "VAT", "TIN", True,
           [("VAT 12%", 12, "standard", True, True, None), ("Zero-rated", 0, "zero", False, False, "Zero-rated sale."),
            ("VAT-exempt", 0, "exempt", False, False, "VAT-exempt sale.")]),
    "SA": ("Saudi Arabia", "SAR", "en-SA", "DD/MM/YYYY", "VAT", "VAT number", False,
           [("VAT 15%", 15, "standard", True, True, None), ("Zero-rated", 0, "zero", False, False, EXPORT),
            ("Exempt", 0, "exempt", False, False, EXEMPT)]),
    "SG": ("Singapore", "SGD", "en-SG", "DD/MM/YYYY", "GST", "GST reg. no.", False,
           [("GST 9%", 9, "standard", True, True, None), ("Zero-rated", 0, "zero", False, False, EXPORT),
            ("Exempt", 0, "exempt", False, False, EXEMPT)]),
    "TH": ("Thailand", "THB", "th-TH", "DD/MM/YYYY", "VAT", "Tax ID", False,
           [("VAT 7%", 7, "standard", True, True, None), ("Zero-rated", 0, "zero", False, False, EXPORT),
            ("Exempt", 0, "exempt", False, False, EXEMPT)]),
    "US": ("United States", "USD", "en-US", "MM/DD/YYYY", "Sales tax", "EIN", False,
           [("No sales tax", 0, "exempt", True, True, None), ("Resale (exempt)", 0, "exempt", False, False, "Sale for resale; exemption certificate on file.")]),
    "ZA": ("South Africa", "ZAR", "en-ZA", "YYYY/MM/DD", "VAT", "VAT number", True,
           [("VAT 15%", 15, "standard", True, True, None), ("Zero-rated", 0, "zero", False, False, EXPORT),
            ("Exempt", 0, "exempt", False, False, EXEMPT)]),
}
OTHER = ("Other", "USD", "en-US", "YYYY-MM-DD", "Tax", "Tax ID", False,
         [("No tax", 0, "exempt", True, True, None)])

LOCALES = ["en-US", "en-GB", "en-AU", "en-CA", "en-IN", "en-PH", "en-SG", "en-NZ", "en-ZA", "en-AE", "en-HK", "en-MY",
           "en-SA", "de-DE", "fr-FR", "es-ES", "it-IT", "nl-NL", "pt-BR", "ja-JP", "zh-CN", "th-TH", "ko-KR"]
DATE_FORMATS = ["YYYY-MM-DD", "DD/MM/YYYY", "MM/DD/YYYY", "DD.MM.YYYY", "DD-MM-YYYY", "YYYY/MM/DD"]

# (thousands separator, decimal separator) for documents printed by the server
SEPARATORS = {"de": (".", ","), "es": (".", ","), "it": (".", ","), "nl": (".", ","), "pt": (".", ","),
              "fr": ("\u202f", ","), "en": (",", "."), "ja": (",", "."), "zh": (",", "."), "th": (",", "."),
              "ko": (",", ".")}


def preset(country: str | None):
    return COUNTRIES.get((country or "").upper(), OTHER)


def countries() -> list[dict]:
    out = [{"code": k, "name": v[0], "currency": v[1], "locale": v[2], "date_format": v[3], "tax_label": v[4],
            "tax_id_label": v[5], "prices_include_tax": v[6],
            "taxes": [{"name": t[0], "rate": t[1], "kind": t[2]} for t in v[7]]} for k, v in COUNTRIES.items()]
    return sorted(out, key=lambda c: c["name"]) + [{"code": "", "name": OTHER[0], "currency": "", "locale": OTHER[2],
                                                    "date_format": OTHER[3], "tax_label": OTHER[4], "tax_id_label": OTHER[5],
                                                    "prices_include_tax": False, "taxes": [{"name": "No tax", "rate": 0, "kind": "exempt"}]}]
