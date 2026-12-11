"""
Bulk Order Service - Fixed version
- Adds missing methods (reset_statistics, clear_order_history)
- Removes methods that don't exist (get_timeline_data etc were referenced but undefined)
- In-memory order history for fast UI
"""

import logging
import asyncio
from datetime import datetime, timedelta
from typing import List, Dict, Optional
from collections import defaultdict, deque
from fastapi import UploadFile

logger = logging.getLogger(__name__)

# Session manager injected at startup
session_manager = None

def set_session_manager(sm):
    global session_manager
    session_manager = sm
    logger.info("✅ Session manager injected into bulk_order_service")


class BulkOrderService:
    ADMIN_DATA_SIZE = 362

    def __init__(self):
        self.active_batches: Dict[str, dict] = {}
        self.order_history: deque = deque(maxlen=10000)
        # BUG FIX (2026-08, item 5): update_order_status() used to find an
        # order by scanning self.order_history in reverse, comparing IDs one
        # at a time -- O(n) per response, against a deque shared by every
        # user/hub that can hold up to 10,000 entries. Under a large fast
        # bulk send (20,000+ orders), that scan cost climbs as the deque
        # fills, on the exact hot path (one call per hub response) that
        # frees up MMTP window room for the next send -- a very plausible
        # cause of the reported "starts around 4000/s, decays toward
        # 1000/s" behavior, since a response-processing slowdown directly
        # throttles how fast the window reopens for sending. This index
        # gives O(1) lookup by order_id; kept in sync with order_history's
        # own eviction (see save_order_to_history/clear_order_history) so
        # it never grows unbounded or goes stale.
        self.order_index: Dict[str, dict] = {}
        self.analytics_cache: Dict[str, dict] = {}
        self.cache_timestamp = datetime.utcnow()

        # Fast in-memory counters for instant UI feedback
        self.stats_sent = defaultdict(int)
        self.stats_accepted = defaultdict(int)
        self.stats_rejected = defaultdict(int)
        self.stats_executed = defaultdict(int)
        self.stats_pending = defaultdict(int)

        self.update_counter = 0
        self.cache_invalidation_threshold = 500

    # ========================================================================
    # FILE PARSING
    # ========================================================================

    async def parse_order_file(self, file: UploadFile, user_id: int) -> Dict:
        try:
            content = await file.read()
            text = content.decode('utf-8')
            lines = text.split('\n')

            valid_orders = []
            invalid_lines = []

            for idx, line in enumerate(lines, start=1):
                # FIX: rstrip only — preserve leading spaces which are meaningful
                # in fixed-width MMTP message format. strip() would corrupt offsets.
                line = line.rstrip('\r\n')
                if not line:
                    continue
                if len(line) < self.ADMIN_DATA_SIZE:
                    invalid_lines.append(idx)
                    continue
                app_data = line[self.ADMIN_DATA_SIZE:]
                valid_orders.append(app_data)

            batch_id = f"{user_id}_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}"
            self.active_batches[batch_id] = {
                'user_id': user_id,
                'orders': valid_orders,
                'total': len(valid_orders),
                'sent': 0,
                'current_index': 0,
                'created_at': datetime.utcnow(),
                'filename': file.filename
            }

            return {
                'batch_id': batch_id,
                'total_orders': len(lines),
                'valid_orders': len(valid_orders),
                'invalid_lines': invalid_lines,
                'filename': file.filename,
                'orders': valid_orders[:10]
            }
        except Exception as e:
            logger.error(f"Error parsing file: {e}", exc_info=True)
            raise

    def get_batch_info(self, batch_id: str) -> Optional[Dict]:
        return self.active_batches.get(batch_id)

    def get_order_from_batch(self, batch_id: str, index: int) -> Optional[str]:
        batch = self.active_batches.get(batch_id)
        if not batch:
            return None
        if 0 <= index < len(batch['orders']):
            return batch['orders'][index]
        return None

    # ========================================================================
    # ORDER TRACKING (in-memory)
    # ========================================================================

    def _append_order_history_entry(self, order: dict):
        """
        Single shared append path for self.order_history, so eviction and
        self.order_index are ALWAYS kept in sync no matter which caller is
        adding an entry (a live send via save_order_to_history() below, or
        a session restore repopulating from Redis -- see main.py's
        /api/sessions/restore). Splitting that eviction bookkeeping across
        multiple call sites is exactly how it drifted out of sync before.
        """
        if len(self.order_history) == self.order_history.maxlen:
            oldest = self.order_history[0]
            self.order_index.pop(oldest['i'], None)
        self.order_history.append(order)
        self.order_index[order['i']] = order

    def save_order_to_history(
        self,
        user_id: int,
        hub_name: str,
        order_id: str,
        raw_message: str,
        message_type: str,
        direction: str = 'sent',
        batch_id: Optional[str] = None
    ):
        """Save order to in-memory history for fast UI display."""
        order = {
            'u': user_id,
            'h': hub_name,
            'i': order_id,
            'm': message_type,
            's': 'pending',
            'r': None,
            't': datetime.utcnow()
        }
        self._append_order_history_entry(order)

        cache_key = f"{user_id}_{hub_name}"
        self.stats_sent[cache_key] += 1
        self.stats_pending[cache_key] += 1

        self.update_counter += 1
        if self.update_counter >= self.cache_invalidation_threshold:
            self.analytics_cache.clear()
            self.update_counter = 0

    def update_order_status(self, order_id: str, response_type: str, response_data: str):
        # BUG FIX (2026-08, item 5): O(1) index lookup instead of a reverse
        # linear scan over up to 10,000 history entries -- see order_index's
        # own comment in __init__ for why this matters under heavy load.
        order = self.order_index.get(order_id)

        if not order:
            return

        cache_key = f"{order['u']}_{order['h']}"
        old_status = order['s']

        # ── Counting rules (mirrors frontend and session_manager): ────────────
        # 0172           → accepted (always count; independent of trades)
        # 0144 or 0147   → rejected (hub sends both; count only the first)
        # 0182           → rejected (standalone; always count)
        # 0105           → executed: simple count of 0105 messages received
        # 0103           → Trade Creation Notice: informational only, do NOT count
        # ─────────────────────────────────────────────────────────────────────
        if response_type == '0172':
            order['s'] = 'accepted'
            order['r'] = response_type
            if old_status == 'pending':
                self.stats_pending[cache_key] = max(0, self.stats_pending[cache_key] - 1)
            self.stats_accepted[cache_key] += 1

        elif response_type in ('0144', '0147'):
            # Count only if no rejection has been counted yet for this order
            if order.get('_rejection_counted'):
                order['s'] = 'rejected'  # update display but don't double-count
            else:
                order['_rejection_counted'] = True
                order['s'] = 'rejected'
                order['r'] = response_type
                if old_status == 'pending':
                    self.stats_pending[cache_key] = max(0, self.stats_pending[cache_key] - 1)
                self.stats_rejected[cache_key] += 1

        elif response_type == '0182':
            order['s'] = 'rejected'
            order['r'] = response_type
            if old_status == 'pending':
                self.stats_pending[cache_key] = max(0, self.stats_pending[cache_key] - 1)
            self.stats_rejected[cache_key] += 1

        elif response_type == '0105':
            # Executed = simple count of every 0105 message received.
            # No trade-pairing math (floor/ceil of raw/2) — the user will
            # handle trade semantics separately in a future iteration.
            # Kept in sync with session_manager.py (Redis) and orders.js
            # (live frontend) — all three must agree or the count will
            # visibly differ between live view and post-refresh view.
            order['s'] = 'executed'
            order['r'] = response_type
            self.stats_executed[cache_key] += 1

        elif response_type == '0103':
            # 0103 = Trade Creation Notice — informational only. Do NOT count.
            pass

        self.update_counter += 1
        if self.update_counter >= self.cache_invalidation_threshold:
            self.analytics_cache.clear()
            self.update_counter = 0

        if session_manager:
            asyncio.create_task(
                session_manager.update_order_response(
                    order['u'], order['h'], order_id, response_type, response_data
                )
            )

    # ========================================================================
    # ANALYTICS
    # ========================================================================

    def get_analytics(self, user_id: int, hub_name: Optional[str] = None, time_range: str = '24h') -> Dict:
        cache_key = f"{user_id}_{hub_name}_{time_range}"
        if cache_key in self.analytics_cache:
            if (datetime.utcnow() - self.cache_timestamp).total_seconds() < 5:
                return self.analytics_cache[cache_key]

        stats_key = f"{user_id}_{hub_name}"
        total = self.stats_sent[stats_key]

        stats = {
            'total_sent': total,
            'accepted': self.stats_accepted[stats_key],
            'rejected': self.stats_rejected[stats_key],
            'executed': self.stats_executed[stats_key],
            'pending': self.stats_pending[stats_key],
            'acceptance_rate': (self.stats_accepted[stats_key] / total * 100) if total > 0 else 0.0,
            'execution_rate': (self.stats_executed[stats_key] / total * 100) if total > 0 else 0.0,
            'rejection_rate': (self.stats_rejected[stats_key] / total * 100) if total > 0 else 0.0,
        }

        self.analytics_cache[cache_key] = stats
        self.cache_timestamp = datetime.utcnow()
        return stats

    def get_order_history(self, user_id: int, hub_name: Optional[str] = None, limit: int = 100) -> List[Dict]:
        filtered = []
        for order in reversed(self.order_history):
            if order['u'] != user_id:
                continue
            if hub_name and order['h'] != hub_name:
                continue
            filtered.append({
                'user_id': order['u'],
                'hub_name': order['h'],
                'order_id': order['i'],
                'message_type': order['m'],
                'status': order['s'],
                'response_type': order['r'],
                'created_at': order['t']
            })
            if len(filtered) >= limit:
                break
        return filtered

    def reset_statistics(self, user_id: int):
        """Reset all in-memory statistics for a user."""
        keys_to_reset = [k for k in self.stats_sent if k.startswith(f"{user_id}_")]
        for key in keys_to_reset:
            self.stats_sent[key] = 0
            self.stats_accepted[key] = 0
            self.stats_rejected[key] = 0
            self.stats_executed[key] = 0
            self.stats_pending[key] = 0
        self.analytics_cache.clear()
        logger.info(f"✅ Statistics reset for user {user_id}")

    def clear_order_history(self, user_id: int):
        """Remove all in-memory order history for a user."""
        self.order_history = deque(
            (o for o in self.order_history if o['u'] != user_id),
            maxlen=10000
        )
        # BUG FIX (2026-08, item 5 follow-up): order_index used to only be
        # maintained on append/eviction (see save_order_to_history) -- this
        # never removed this user's entries when their history was cleared,
        # so those dicts (and their order_ids) stayed in order_index forever,
        # an unbounded memory leak for anyone who repeatedly loads and
        # clears large files.
        stale_ids = [oid for oid, o in self.order_index.items() if o['u'] == user_id]
        for oid in stale_ids:
            del self.order_index[oid]
        self.analytics_cache.clear()
        logger.info(f"✅ Order history cleared for user {user_id}")

    # ========================================================================
    # SESSION SYNC
    # ========================================================================

    async def sync_stats_to_redis(self, user_id: int, hub_name: str):
        if not session_manager:
            return
        cache_key = f"{user_id}_{hub_name}"
        stats_key = f"session_stats:{user_id}:{hub_name}"
        await session_manager.redis.hset(stats_key, mapping={
            "sent":     str(self.stats_sent[cache_key]),
            "accepted": str(self.stats_accepted[cache_key]),
            "rejected": str(self.stats_rejected[cache_key]),
            "executed": str(self.stats_executed[cache_key]),
            "pending":  str(self.stats_pending[cache_key])
        })

    # ========================================================================
    # CLEANUP
    # ========================================================================

    def cleanup_old_data(self, max_age_hours: int = 24):
        cutoff = datetime.utcnow() - timedelta(hours=max_age_hours)
        old = [bid for bid, b in self.active_batches.items() if b['created_at'] < cutoff]
        for bid in old:
            del self.active_batches[bid]
        if old:
            logger.info(f"Cleaned {len(old)} old batches")
        self.analytics_cache.clear()


# Global instance
bulk_order_service = BulkOrderService()