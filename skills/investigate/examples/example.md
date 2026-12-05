<!-- Illustrative example. The product, numbers, files and IDs are invented; the shape and density are what a real report should match. -->

# Group bookings send no confirmation email to attendees

**🐞 Bug · High confidence**: the customer's booking asks for a confirmation email, the attendees' bookings don't.

### Where it breaks
| Step | Confirmation email | |
|---|---|---|
| Customer adds an attendee and picks times | Not involved yet | ✅ |
| **Booking saved** | Customer's booking asks for an email, **attendees' bookings don't** | ❌ |
| Booking system sends emails | Customer gets one, attendee gets nothing | ❌ |
| Attendee arrives | No record of the booking on their side | ⚠️ |

### Field by field
| | Attendee confirmation email |
|---|---|
| **What it is** | The booking system emails the attendee their time, place and cancellation link |
| **Attendee's email address** | `attendee.email` collected on the booking form ✅ (37 of 37 attendee lines have one) |
| **App builds the attendee booking** | `send_email` set to `false` ❌ |
| **App sends it when booking** | `sendEmail: false` on the attendee line ❌ |
| **Booking system stores** | `emailRequested` = false ✅ (37 of 37) |
| **Booking system sends** | Nothing to the attendee ✅ |
| **Shown to customers** | No |
| **Fix** | Set `send_email` from `!is_retry` → booking system sends on first save |

### What it means
- **Customers see nothing wrong.** Their own confirmation arrives as normal.
- **Attendees get no confirmation**, so they have no time, place or cancellation link.
- **Whether attendees have missed bookings because of it is unknown.** No-show data hasn't been checked.

### Root cause
**Attendee bookings are saved with email turned off, and the booking system only emails when it's asked to.**
- **The value was right there:** the customer's booking a few lines above asks for an email, and the attendee's email address is already on the attendee's line.
- **The booking system treats "no email" as a normal choice.** It accepts the booking and sends nothing, with no error.
- **Since 3 Oct:** commit `4f2a9c1`, "stop duplicate emails on retry", turned it off for every attendee save, not just retries.
- **Why nobody spotted it:** the retry fix was tested only for "no duplicates", which no email at all also passes, and testers book groups with their own address for every attendee.

### Proof
- ✅ **Attendee saves ask for no email.** All 37 attendee bookings since 3 Oct were saved with email off (save logs).
- ✅ **Control:** all 37 matching customer bookings were saved with email on, and the booking system shows them as delivered.
- ✅ **When it changed:** `git log -S send_email` points to `4f2a9c1`; the line was on before it.
- ✅ **Counter-example explained:** one attendee did get an email (booking 7781), because support re-sent it by hand.
- ⚠️ **No duplicates after the fix.** Expected, because the retry branch keeps email off. Not tested yet.

### Fix
- **Ask for the email on an attendee's first save, and only skip it on a retry.** About 4 lines plus a test.
- **Affected:** 37 attendee bookings on QA since 3 Oct. Production isn't checked.

### Still open
- **Duplicates:** run one group booking with a forced retry on QA and count the emails.
- **Production:** count attendee bookings saved with email off since the 3 Oct release.

### Next
→ **Ship the fix to develop and promote it to QA**, where it was reported.
→ Re-send confirmations to the 37 affected attendees from the booking system.

### For the developer
| Path | Endpoint | Code |
|---|---|---|
| Group booking, save | `POST /api/bookings/group` | `party.rs:212` |
| Group booking, retry after a timeout | `POST /api/bookings/group` | `party.rs:240` |

Both build attendee lines in `attendee_booking` (`party.rs:205`), so one change covers them both:

```rust
// party.rs:212, inside attendee_booking
send_email: !is_retry,
```

| | |
|---|---|
| **Value source** | `is_retry` is already passed in by both callers (`party.rs:198`) |
| **Impact** | No migration or flag; new bookings only |
| **Leave alone** | Customer's own booking `party.rs:188` (already right) · reminder job `reminders.rs:40` (reads the stored flag, unaffected) |
| **Test** | `tests/party.rs` (pattern at :120): attendee first save sends email on; retry sends email off |
| **Pass after deploy** | Group booking on DEV, then QA → booking system shows a delivered email for the attendee (was none) |
| **Past bookings** | Attendee bookings since 3 Oct with email off → re-send from the booking system |

<sub>`booking-service` @ `a1b2c3d` · QA · 13 Nov 2026</sub>
