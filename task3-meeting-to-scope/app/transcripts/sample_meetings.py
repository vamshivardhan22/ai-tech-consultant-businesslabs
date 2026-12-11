"""Three structured client meeting transcripts (plus role-play templates for audio recording)."""

from __future__ import annotations

SAMPLE_MEETINGS: list[dict[str, str]] = [
    {
        "id": "MTG-A",
        "project_name": "MetroPro Directory Modernization",
        "meeting_label": "Meeting A — Initial Discovery (Search, Filters & Mobile)",
        "meeting_date": "2026-12-10",
        "transcript_text": """[00:00:15] Consultant (Vamshi): Thanks for joining today, Maya. Walk us through what is slowing visitors down on MetroPro right now.
[00:00:42] Client (Maya): Our website search isn't great. Right now people type a keyword and get too many irrelevant contractors, so we want customers to find products and verified contractors faster.
[00:01:18] Client (Maya): Specifically, we need category and location radius filters on the search results sidebar, and maybe a toggle to show only Verified members first.
[00:01:55] Consultant (Vamshi): Do you know if your current Brilliant Directories plan already has sidebar search filters or Verified member badges turned on?
[00:02:14] Client (Maya): Honestly I'm not sure—we also thought maybe add an AI natural-language search assistant on the homepage if it's not too expensive.
[00:03:02] Client (Maya): Also, on mobile phones our search bar feels cramped and members complain they can't upload a new profile logo easily. We want the mobile search drawer cleaned up and an easier way for us to update our own site header logo.
[00:04:10] Consultant (Vamshi): Got it. What's your target launch window and budget expectation?
[00:04:30] Client (Maya): Ideally live by January 20, and we'd like to keep Phase 1 lean—avoid custom coding anything the platform already supports out of the box.""",
    },
    {
        "id": "MTG-B",
        "project_name": "CraftMarket Checkout & Notifications",
        "meeting_label": "Meeting B — E-Commerce Checkout & Payment Integration",
        "meeting_date": "2026-12-11",
        "transcript_text": """[00:00:10] Consultant (Vamshi): Hey Daniel, let's cover your checkout and payment workflow requirements.
[00:00:35] Client (Daniel): We're launching paid featured memberships next month. First, we need Stripe recurring subscriptions configured properly so cards don't fail on live checkout.
[00:01:15] Client (Daniel): Second, we want automated email notifications whenever a member upgrades or a renewal payment fails, plus custom welcome email copy for Gold tier sign-ups.
[00:02:04] Client (Daniel): Third, we want a custom checkout coupon rule where annual subscribers automatically get a complimentary featured homepage spotlight for 30 days, and an external webhook pushing paid orders to our accounting tool Xero.
[00:03:00] Consultant (Vamshi): Any compliance or tax requirements?
[00:03:20] Client (Daniel): Invoices must display GBP currency and include our UK VAT registration number. Target go-live is February 5.""",
    },
    {
        "id": "MTG-C",
        "project_name": "MetroPro Directory Modernization",
        "meeting_label": "Meeting C — Follow-Up & Scope Change (Links to Meeting A)",
        "meeting_date": "2026-12-12",
        "transcript_text": """[00:00:12] Consultant (Vamshi): Hi Maya, thanks for reviewing the initial MetroPro Scope of Work. What changed since Thursday?
[00:00:40] Client (Maya): Good news and a few changes. First, after seeing how much the AI natural-language search assistant would add, let's remove the AI search assistant completely from Phase 1.
[00:01:15] Client (Maya): Second, for the mobile search drawer, instead of just restyling it, we want it to persist the user's last 3 search filters in local storage and show instant result counts.
[00:01:55] Client (Maya): Third, we also need a new Saved Search Email Alert feature so visitors get weekly emails when new verified contractors match their saved filter.
[00:02:38] Client (Maya): Oh, and one big extra thing—our operations team wants a real-time two-way NetSuite ERP inventory sync connected to member product listings. Can we squeeze that in before a moved-up January 10 deadline?
[00:03:15] Consultant (Vamshi): That NetSuite ERP sync and earlier January 10 date will definitely affect scope and require a separate Change Order check before approval.""",
    },
]
