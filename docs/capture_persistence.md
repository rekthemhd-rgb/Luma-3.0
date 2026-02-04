# Always-on Capture Persistence

## Overview
Always-on capture now persists buffered transcript segments to the database as they arrive. Each always-on capture session creates a `conversation_sessions` record with `channel="always_on_capture"`, and every buffered segment is written as a `transcript_segments` row tied to that session. This keeps the in-memory ring buffer and database in sync while still deferring summary creation until you explicitly persist.

## Data flow
1. **`POST /capture/segment`**
   - Creates (or reuses) a `conversation_sessions` record in `CAPTURING` state.
   - Writes a `transcript_segments` row for the incoming segment.
   - Adds the segment to the in-memory ring buffer; segments trimmed from the buffer are removed from the database.

2. **`POST /capture/persist`**
   - Drains the in-memory buffer and generates a `conversation_summaries` row.
   - The summary now stores `segment_ids_json` containing the transcript segment ids referenced by that summary.
   - Updates the session status to `SAVE` with an `ended_at` timestamp.

3. **`POST /capture/wipe`**
   - Clears the in-memory buffer and deletes all buffered transcript segments for the active session.
   - Marks the capture session as `DISCARD` with an `ended_at` timestamp.

## Retention and privacy
- The privacy policy purge (`POST /privacy/purge_now`) enforces retention by deleting `transcript_segments` and `conversation_summaries` once the session falls outside the configured retention windows.
- Temporary (non-saved) sessions are also purged based on the temporary buffer TTL once they are ended.

## Notes
- Multi-speaker detection still gates persistence with the existing confirmation flow.
- Segment ids are stored in `conversation_summaries.segment_ids_json` to provide a stable reference to the underlying transcript segments included in each summary.
