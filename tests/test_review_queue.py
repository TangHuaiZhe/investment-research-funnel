import unittest

from review_queue import build_queue


class ReviewQueueTests(unittest.TestCase):
    def setUp(self):
        self.run = {
            'demo': False, 'as_of': '2026-12-04', 'input_sha256': 'snapshot-hash',
            'config': {'max_per_sector_market': 3, 'max_per_strategy': 5, 'top_n': 15},
            'candidates': [
                {'ticker': ticker, 'issuer_id': ticker, 'market': 'CN',
                 'sector': 'industrial', 'strategy': 'recovery', 'period_end': '2025-12-31',
                 'in_cooldown': ticker == 'C'}
                for ticker in ('A', 'B', 'C', 'D')
            ],
        }
        self.document = {'as_of': '2026-12-04', 'input_sha256': 'snapshot-hash', 'reviews': []}

    def review(self, ticker, decision='advance'):
        return dict(ticker=ticker, decision=decision, reason='evidence review',
                    company='product', industry='market', why_now='recent order', invalidation='order cancellation',
                    evidence=[
                        dict(kind=kind, url=f'https://example.org/{kind}', fact='source fact',
                             published_on='2026-10-31', period_end='2026-09-30')
                        for kind in ('financial', 'company', 'industry')
                    ])

    def test_advances_only_reviewed_candidates_outside_cooldown(self):
        self.document['reviews'] = [self.review('A', 'exclude'), self.review('B'), self.review('C')]
        result = build_queue(self.run, self.document)
        self.assertEqual([r['ticker'] for r in result['selected']], ['B'])
        self.assertEqual(result['deferred'], ['C'])
        self.assertEqual(result['counts']['unreviewed'], 1)
        self.assertEqual(result['counts']['exclude'], 1)

    def test_rejects_post_cutoff_and_incomplete_evidence(self):
        review = self.review('A')
        self.document['reviews'] = [review]
        review['evidence'][0]['published_on'] = '2026-12-05'
        with self.assertRaisesRegex(ValueError, 'post-cutoff'):
            build_queue(self.run, self.document)
        del review['evidence'][0]
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            build_queue(self.run, self.document)

    def test_review_binds_to_input_hash(self):
        self.document['input_sha256'] = 'other'
        with self.assertRaisesRegex(ValueError, 'must match'):
            build_queue(self.run, self.document)
