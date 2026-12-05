<!-- Illustrative example. The product, numbers, files and IDs are invented; the shape and density are what a real report should match. -->

# Group bookings send no confirmation email to guests

**🐞 Bug · High confidence**: the member's booking asks for a confirmation email, the guests' bookings don't.

### Where it breaks
| Step | Confirmation email | |
|---|---|---|
| Member adds a guest and picks times | Not involved yet | ✅ |
| **Booking saved** | Member's booking asks for an email, **guests' bookings don't** | ❌ |
| Booking system sends emails | Member gets one, guest gets nothing | ❌ |
| Guest arrives | No record of the booking on their side | ⚠️ |

### Field by field
| | Guest confirmation email |
|---|---|
| **What it is** | The booking system emails the guest their time, place and cancellation link |
| **Guest's email address** | `guest.email` collected on the booking form ✅ (37 of 37 guest lines have one) |
| **App builds the guest booking** | `send_email` set to `false` ❌ |
| **App sends it when booking** | `sendEmail: false` on the guest line ❌ |
| **Booking system stores** | `emailRequested` = false ✅ (37 of 37) |
| **Booking system sends** | Nothing to the guest ✅ |
| **Shown to members** | No |
| **Fix** | Set `send_email` from `!is_retry` → booking system sends on first save |

### What it means
- **Members see nothing wrong.** Their own confirmation arrives as normal.
- **Guests get no confirmation**, so they have no time, place or cancellation link.
- **Whether guests have missed bookings because of it is unknown.** No-show data hasn't been checked.

### Root cause
**Guest bookings are saved with email turned off, and the booking system only emails when it's asked to.**
- **The value was right there:** the member's booking a few lines above asks for an email, and the guest's email address is already on the guest's line.
- **The booking system treats "no email" as a normal choice.** It accepts the booking and sends nothing, with no error.
- **Since 3 Oct:** commit `4f2a9c1`, "stop duplicate emails on retry", turned it off for every guest save, not just retries.
- **Why nobody spotted it:** the retry fix was tested only for "no duplicates", which no email at all also passes, and testers book groups with their own address for every guest.

### Proof
- ✅ **Guest saves ask for no email.** All 37 guest bookings since 3 Oct were saved with email off (save logs).
- ✅ **Control:** all 37 matching member bookings were saved with email on, and the booking system shows them as delivered.
- ✅ **When it changed:** `git log -S send_email` points to `4f2a9c1`; the line was on before it.
- ✅ **Counter-example explained:** one guest did get an email (booking 7781), because support re-sent it by hand.
- ⚠️ **No duplicates after the fix.** Expected, because the retry branch keeps email off. Not tested yet.

### Fix
- **Ask for the email on a guest's first save, and only skip it on a retry.** About 4 lines plus a test.
- **Affected:** 37 guest bookings on QA since 3 Oct. Production isn't checked.

### Still open
- **Duplicates:** run one group booking with a forced retry on QA and count the emails.
- **Production:** count guest bookings saved with email off since the 3 Oct release.

### Next
→ **Ship the fix to develop and promote it to QA**, where it was reported.
→ Re-send confirmations to the 37 affected guests from the booking system.

### For the developer
| Path | Endpoint | Code |
|---|---|---|
| Group booking, save | `POST /api/bookings/group` | `party.rs:212` |
| Group booking, retry after a timeout | `POST /api/bookings/group` | `party.rs:240` |

Both build guest lines in `guest_booking` (`party.rs:205`), so one change covers them both:

```rust
// party.rs:212, inside guest_booking
send_email: !is_retry,
```

| | |
|---|---|
| **Value source** | `is_retry` is already passed in by both callers (`party.rs:198`) |
| **Impact** | No migration or flag; new bookings only |
| **Leave alone** | Member's own booking `party.rs:188` (already right) · reminder job `reminders.rs:40` (reads the stored flag, unaffected) |
| **Test** | `tests/party.rs` (pattern at :120): guest first save sends email on; retry sends email off |
| **Pass after deploy** | Group booking on DEV, then QA → booking system shows a delivered email for the guest (was none) |
| **Past bookings** | Guest bookings since 3 Oct with email off → re-send from the booking system |

<sub>`booking-service` @ `a1b2c3d` · QA · 13 Nov 2026</sub>
