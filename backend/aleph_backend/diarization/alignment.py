"""Align word timestamps with meeting-wide turns without inventing identities."""
import json
from bisect import bisect_left
from collections import defaultdict


def label_segments(segments, chunks, turns):
    turns = sorted(turns, key=lambda t: (t[0], t[1]))
    labels = {}
    for _, _, speaker in turns:
        if speaker not in labels: labels[speaker] = f'Speaker #{len(labels)+1}'
    # Exclusive turns do not overlap; binary search avoids scanning four hours
    # of speaker turns for every word in a long meeting.
    ends = [end for _, end, _ in turns]
    offsets = {chunk['chunk_number']: chunk['start_sec'] for chunk in chunks}

    def speaker_for(start, end):
        overlaps = defaultdict(float)
        index = bisect_left(ends, start)
        for position in range(index, len(turns)):
            turn_start, turn_end, speaker = turns[position]
            if turn_start >= end: break
            overlap = max(0., min(end, turn_end)-max(start, turn_start))
            overlaps[speaker] += overlap
        if not overlaps or max(overlaps.values()) <= 0: return None
        return labels[max(overlaps, key=overlaps.get)]

    result = []
    for segment in segments:
        offset = offsets[segment['chunk_number']]
        words = json.loads(segment.get('words') or 'null')
        if words:
            parts = [(offset+w['start'], offset+w['end'], w['text']) for w in words]
        else:
            parts = [(segment['start_sec'], segment['end_sec'], segment['transcript'])]
        # Never merge across original segments/chunks. Keep punctuation and
        # Whisper's original word spacing when splitting at a speaker change.
        groups = []
        for start, end, text in parts:
            speaker = speaker_for(start, end)
            if groups and groups[-1]['speaker'] == speaker:
                groups[-1]['end_sec'] = end
                groups[-1]['transcript'] += text
            else:
                groups.append(dict(chunk_number=segment['chunk_number'], start_sec=start,
                                   end_sec=end, transcript=text, speaker=speaker))
        for group in groups:
            group['transcript'] = group['transcript'].strip()
            if group['transcript']: result.append(group)
    return result
