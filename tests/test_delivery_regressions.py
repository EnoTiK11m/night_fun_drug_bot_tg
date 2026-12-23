from unittest.mock import AsyncMock, patch
from types import SimpleNamespace

from test_database_integration import TempDatabaseTestCase
from app.services.search import ProgressiveSearch, SearchBudgetExceeded
from app.storage import database as db
from app.telegram import application as bot


def post(pid, tags="test"):
    return {"id": pid, "tags": tags, "file_url": f"https://example.test/{pid}.jpg", "rating": "s"}


class DeliveryRegressionTests(TempDatabaseTestCase):
    async def test_new_results_after_exhaustion(self):
        api = SimpleNamespace(search=AsyncMock(side_effect=[[post(1)], [], [post(2), post(1)]]))
        service = ProgressiveSearch(api)
        first = await service.select(1, "test", set(), {})
        await service.delivered(1, "test", first)
        await db.mark_post_sent(1, 1)
        self.assertIsNone(await service.select(1, "test", set(), {}))
        self.assertEqual((await service.select(1, "test", set(), {}))["id"], 2)
        self.assertEqual([c.kwargs["pid"] for c in api.search.await_args_list], [0, 1, 0])

    async def test_burst_resumes_across_restart(self):
        await db.add_subscription(1, "test", 10)
        newest = 42

        async def search(*args, pid, limit, **kwargs):
            start = newest - pid * limit
            return [post(i) for i in range(start, max(0, start - limit), -1)]

        api = SimpleNamespace(search=search)
        await ProgressiveSearch(api).select(1, "test", set(), {}, subscription=True)
        newest += 1050
        with self.assertRaises(SearchBudgetExceeded):
            await ProgressiveSearch(api).select(1, "test", set(), {}, subscription=True)
        service = ProgressiveSearch(api)
        item = await service.select(1, "test", set(), {}, subscription=True)
        self.assertEqual(item["id"], 43)
        await service.delivered(1, "test", item, subscription=True)
        newest = 343
        item = await service.select(1, "test", set(), {}, subscription=True)
        self.assertEqual(item["id"], 44)

    async def test_pending_is_excluded_not_viewed_and_ack_is_fenced(self):
        for q in ("a", "b"):
            await db.add_subscription(1, q, 10)
        await db.enqueue_subscription_digest(1, "a", post(42))
        service = ProgressiveSearch(None)
        self.assertEqual(await service._seen(1, "b", [post(42)], True), {42})
        self.assertNotIn(42, await db.get_sent_post_ids(1))
        token, items = await db.claim_subscription_digest(1)
        keys = [i["digest_item_key"] for i in items]
        await db.finish_subscription_digest_claim(1, "wrong", keys)
        self.assertNotIn(42, await db.get_sent_post_ids(1))
        await db.finish_subscription_digest_claim(1, token, keys)
        self.assertIn(42, await db.get_sent_post_ids(1))
        self.assertEqual(await service._seen(1, "b", [post(42)], True), {42})
        self.assertEqual(await service._seen(2, "b", [post(42)], True), set())

    async def test_legacy_duplicates_and_changed_filters(self):
        for q in ("a", "b"):
            await db.add_subscription(1, q, 10)
            await db.enqueue_subscription_digest(1, q, post(42))
        await db.enqueue_subscription_digest(1, "a", post(43, "removed"))
        await db.enqueue_subscription_digest(1, "b", post(44, "other"))
        token, items = await db.claim_subscription_digest(1)
        await db.add_to_blacklist(1, "removed")
        await db.update_subscription_options(1, "b", {"extra_blacklist": "other"})
        allowed = await db.prepare_digest_delivery(1, token, items, {})
        self.assertEqual([i["id"] for i in allowed], [42])
        await db.finish_subscription_digest_claim(1, token, [allowed[0]["digest_item_key"]])
        self.assertEqual(await db.count_subscription_digest(1), 0)
        self.assertEqual(await db.get_sent_post_ids(1), {42})

    async def test_hold_is_user_scoped_and_expires(self):
        service = ProgressiveSearch(None)
        await service.hold(1, "a", post(42), ambiguous=True)
        self.assertEqual(await service._seen(1, "b", [post(42)], True), {42})
        self.assertEqual(await service._seen(2, "a", [post(42)], False), set())
        async with db.connect_db() as conn:
            await conn.execute("UPDATE delivery_hold SET retry_at='2000-01-01'")
            await conn.commit()
        self.assertEqual(await service._seen(1, "a", [post(42)], False), set())

    async def test_stale_cache_excluded_even_with_newer_rows(self):
        await db.add_subscription(1, "test", 10)
        await db.replace_subscription_cache(1, "test", [post(1), post(2)])
        async with db.connect_db() as conn:
            await conn.execute("UPDATE subscription_cache SET cached_at='2000-01-01' WHERE post_id=1")
            await conn.commit()
        items, _ = await db.get_subscription_cache(1, "test")
        self.assertEqual([p["id"] for p in items], [2])

    async def test_failed_claim_yields_to_next_batch(self):
        for user in range(1, 52):
            await db.add_subscription(user, "test", 10)
        batch = await db.get_due_subscriptions()
        self.assertEqual(len(batch), 50)
        with patch.object(bot, "is_recipient_allowed", return_value=False):
            for item in batch:
                await bot.process_one_subscription(None, item)
        self.assertEqual([s[0] for s in await db.get_due_subscriptions()], [51])

    async def test_confirmed_manual_retry_records_view_once(self):
        await db.save_delivery_failure(1, post(42))
        token, _ = await db.claim_delivery_failures()
        self.assertFalse(await db.delete_delivery_failure_for_post(1, 42, "wrong"))
        self.assertEqual(await db.get_sent_post_ids(1), set())
        self.assertTrue(await db.delete_delivery_failure_for_post(1, 42, token))
        self.assertEqual(await db.get_sent_post_ids(1), {42})
        self.assertEqual(await ProgressiveSearch(None)._seen(1, "other", [post(42)], True), {42})

    async def test_timeout_cannot_be_retried_immediately(self):
        await db.save_delivery_failure(1, post(42))
        await ProgressiveSearch(None).hold(1, "a", post(42), ambiguous=True)
        self.assertEqual(await db.claim_delivery_failures(), (None, []))

    async def test_restore_search_from_sqlite_without_json_checkpoint(self):
        api = SimpleNamespace(search=AsyncMock(return_value=[post(1), post(2)]))
        service = ProgressiveSearch(api)
        first = await service.select(1, "test", set(), {})
        await service.delivered(1, "test", first)
        second = await ProgressiveSearch(api).select(1, "test", set(), {})
        self.assertNotEqual(first["id"], second["id"])
        api.search.assert_awaited_once()
