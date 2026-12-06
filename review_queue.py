"""Build the research queue from an evidence review of a financial scan."""
import argparse
import json
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from funnel import select_queue

DECISIONS = {'advance': '进入深研', 'hold': '待补证', 'exclude': '排除'}
EVIDENCE_KINDS = {'company', 'financial', 'industry'}


def validate_review(review, candidate, cutoff):
    ticker = candidate['ticker']
    decision = review.get('decision')
    if decision not in DECISIONS or not review.get('reason', '').strip():
        raise ValueError(f'{ticker}: decision and reason required')
    evidence = review.get('evidence', [])
    kinds = set()
    for item in evidence:
        published = date.fromisoformat(item['published_on'])
        url = urlsplit(item['url'])
        kind = item['kind']
        if published > cutoff or url.scheme not in ('http', 'https') or not url.hostname:
            raise ValueError(f'{ticker}: invalid evidence URL or post-cutoff evidence')
        if kind not in EVIDENCE_KINDS or not item.get('fact', '').strip():
            raise ValueError(f'{ticker}: evidence type and supporting fact required')
        if kind == 'financial':
            period = date.fromisoformat(item['period_end'])
            if not date.fromisoformat(candidate['period_end']) <= period <= published:
                raise ValueError(f'{ticker}: invalid financial period')
        kinds.add(kind)
    if decision == 'exclude' and not evidence:
        raise ValueError(f'{ticker}: exclusion requires evidence')
    if decision == 'advance':
        required = ('company', 'industry', 'why_now', 'invalidation')
        if kinds != EVIDENCE_KINDS or any(not review.get(field, '').strip() for field in required):
            raise ValueError(f'{ticker}: incomplete industry, company or financial review')


def build_queue(run, document):
    if run['demo'] or (document['as_of'], document['input_sha256']) != (run['as_of'], run['input_sha256']):
        raise ValueError('Review must match the date and input hash of a real scan')
    cutoff = date.fromisoformat(run['as_of'])
    candidates = {r['ticker']: r for r in run['candidates']}
    reviews = {}
    counts = Counter()
    for review in document['reviews']:
        ticker = review['ticker']
        if ticker in reviews or ticker not in candidates:
            raise ValueError(f'Unknown or duplicate candidate: {ticker}')
        validate_review(review, candidates[ticker], cutoff)
        reviews[ticker] = review
        counts[review['decision']] += 1
    eligible = [
        dict(candidate, review=reviews[ticker])
        for ticker, candidate in candidates.items()
        if ticker in reviews and reviews[ticker]['decision'] == 'advance'
    ]
    selected = select_queue(eligible, run['config'])
    return {
        'as_of': run['as_of'], 'input_sha256': run['input_sha256'],
        'counts': dict(total_candidates=len(candidates), reviewed=len(reviews),
                       unreviewed=len(candidates)-len(reviews), advance=counts['advance'],
                       hold=counts['hold'], exclude=counts['exclude'], selected=len(selected)),
        'selected': selected,
        'deferred': [r['ticker'] for r in eligible if r['queue_status']=='deferred'],
        'reviews': list(reviews.values()),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run', type=Path, required=True)
    parser.add_argument('--reviews', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = build_queue(json.loads(args.run.read_text()), json.loads(args.reviews.read_text()))
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output/'reviewed_queue.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result['counts'], ensure_ascii=False))


if __name__ == '__main__':
    main()
