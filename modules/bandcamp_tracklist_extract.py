"""Shared Bandcamp album page tracklist extraction (single JS for all UIs)."""

import json
import re


def normalize_track_duration(duration):
    """Normalize Bandcamp track duration to MM:SS or H:MM:SS, or None if invalid.

    TralbumData often exposes ``duration`` as seconds (float/int). JSON-LD may use ISO 8601
    (e.g. ``P01H01M00S``). DOM extracts usually already use ``MM:SS`` strings.
    """
    if duration is None:
        return None
    if isinstance(duration, bool):
        return None
    if isinstance(duration, (int, float)):
        if duration <= 0:
            return None
        total = int(round(duration))
        hours = total // 3600
        mins = (total % 3600) // 60
        secs = total % 60
        if hours:
            return f"{hours}:{mins:02d}:{secs:02d}"
        return f"{mins:02d}:{secs:02d}"

    s = str(duration).strip()
    if not s:
        return None

    iso = re.match(
        r"^P(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?$",
        s,
        re.IGNORECASE,
    )
    if iso and (iso.group(1) or iso.group(2) or iso.group(3)):
        hours = int(iso.group(1) or 0)
        mins = int(iso.group(2) or 0)
        secs = int(float(iso.group(3) or 0))
        total = hours * 3600 + mins * 60 + secs
        if total <= 0:
            return None
        hours = total // 3600
        mins = (total % 3600) // 60
        secs = total % 60
        if hours:
            return f"{hours}:{mins:02d}:{secs:02d}"
        return f"{mins:02d}:{secs:02d}"

    if re.match(r"^\d{1,3}:\d{2}(:\d{2})?$", s):
        return s

    if re.match(r"^\d+(?:\.\d+)?$", s):
        return normalize_track_duration(float(s))

    return s if ":" in s else None


def normalize_extracted_tracklist(tracks):
    """Normalize duration fields on shared tracklist extract results."""
    if not tracks or not isinstance(tracks, list):
        return tracks
    for track in tracks:
        if not isinstance(track, dict):
            continue
        normalized = normalize_track_duration(track.get("duration"))
        track["duration"] = normalized if normalized else ""
    return tracks

TRACKLIST_EXTRACT_JS = """
        (function() {
            // Helper function to clean track title - removes time patterns, lyrics text, and extra whitespace
            function cleanTrackTitle(text) {
                if (!text) return '';
                text = String(text);
                // bcTruncate leaves "..." / "…" in textContent even when the full title is short (narrow column + video row)
                text = text.replace(/\\s*\\.{3}\\s*$/g, '').replace(/\\s*…\\s*$/g, '').trim();
                // Remove all time patterns (not just at end) - matches patterns like "00:00", "03:33", "00:00 03:33"
                // Pattern: optional whitespace, digits, colon, digits, optional colon and digits, optional whitespace
                text = text.replace(/\\s*\\d{1,2}:\\d{2}(?::\\d{2})?\\s*/g, ' ');
                // Remove "lyrics" text (case-insensitive) - can appear anywhere
                text = text.replace(/\\s*lyrics\\s*/gi, ' ');
                // Remove any leading/trailing numbers with periods (like "01. " or "1. ")
                text = text.replace(/^\\d+\\.\\s*/, '');
                // Clean up multiple spaces and trim
                text = text.replace(/\\s+/g, ' ').trim();
                
                // Remove duplicate title patterns - split by dash and check if parts are identical
                // This handles cases like "Swinging Home - Swinging Home" -> "Swinging Home"
                var originalText = text;
                var parts = text.split(/\\s*[-–—]\\s*/);
                if (parts.length === 2) {
                    var part1 = parts[0].trim();
                    var part2 = parts[1].trim();
                    // DEBUG: Log duplicate detection attempt
                    console.log('cleanTrackTitle: Input="' + originalText + '", Part1="' + part1 + '", Part2="' + part2 + '", Match=' + (part1.toLowerCase() === part2.toLowerCase()));
                    // If both parts are the same (case-insensitive), keep only the first
                    if (part1.toLowerCase() === part2.toLowerCase() && part1.length > 0) {
                        text = part1;
                        console.log('cleanTrackTitle: Duplicate removed! "' + originalText + '" -> "' + text + '"');
                    }
                }
                
                return text;
            }

            // Mobile pages often omit per-row /track/ links; Bandcamp embeds canonical URLs in JSON-LD.
            function buildTrackUrlsByPositionFromJsonLd() {
                var m = {};
                try {
                    var el = document.querySelector('script#tralbum-jsonld[type="application/ld+json"]') ||
                        document.querySelector('script#tralbum-jsonld');
                    if (!el || !el.textContent) return m;
                    var data = JSON.parse(el.textContent.trim());
                    var trackBlock = data && data.track;
                    if (!trackBlock) return m;
                    var ttype = trackBlock['@type'];
                    var typeStr = Array.isArray(ttype) ? ttype.join(' ') : String(ttype || '');
                    if (typeStr.indexOf('ItemList') === -1) return m;
                    var elems = trackBlock.itemListElement;
                    if (!elems || !elems.length) return m;
                    for (var j = 0; j < elems.length; j++) {
                        var li = elems[j];
                        if (!li) continue;
                        var pos = li.position;
                        if (pos == null || pos === '') continue;
                        pos = parseInt(String(pos), 10);
                        if (isNaN(pos) || pos < 1) continue;
                        var rec = li.item;
                        if (!rec) continue;
                        var tid = rec['@id'] || rec.url;
                        if (!tid || String(tid).indexOf('/track/') === -1) continue;
                        try {
                            m[pos] = new URL(String(tid), window.location.href).href.split('#')[0].split('?')[0];
                        } catch (eu) {
                            m[pos] = String(tid).split('#')[0].split('?')[0];
                        }
                    }
                } catch (eall) {}
                return m;
            }

            function buildTracksFromJsonLd() {
                var out = [];
                try {
                    var el = document.querySelector('script#tralbum-jsonld[type="application/ld+json"]') ||
                        document.querySelector('script#tralbum-jsonld');
                    if (!el || !el.textContent) return out;
                    var data = JSON.parse(el.textContent.trim());
                    var trackBlock = data && data.track;
                    if (!trackBlock) return out;
                    var ttype = trackBlock['@type'];
                    var typeStr = Array.isArray(ttype) ? ttype.join(' ') : String(ttype || '');
                    if (typeStr.indexOf('ItemList') === -1) return out;
                    var elems = trackBlock.itemListElement;
                    if (!elems || !elems.length) return out;
                    var ldUrls = buildTrackUrlsByPositionFromJsonLd();
                    for (var j = 0; j < elems.length; j++) {
                        var li = elems[j];
                        if (!li) continue;
                        var pos = li.position;
                        pos = pos == null || pos === '' ? (j + 1) : parseInt(String(pos), 10);
                        if (isNaN(pos) || pos < 1) pos = j + 1;
                        var rec = li.item || {};
                        var rawName = (rec.name || rec.title || '').trim();
                        var cleanedName = cleanTrackTitle(rawName) || ('Track ' + pos);
                        var rowUrl = '';
                        try {
                            rowUrl = resolveTrackUrlFromRow(null, pos, ldUrls) || '';
                            if (!rowUrl) {
                                var tid = rec['@id'] || rec.url || '';
                                if (tid && String(tid).indexOf('/track/') !== -1) {
                                    rowUrl = String(tid).split('#')[0].split('?')[0];
                                }
                            }
                        } catch (eu) { rowUrl = ''; }
                        var dur = '';
                        try {
                            if (rec.duration) dur = String(rec.duration);
                        } catch (ed) {}
                        out.push({
                            index: pos - 1,
                            title: cleanedName,
                            dataNum: String(pos),
                            isPlayable: true,
                            duration: dur,
                            trackInfo: null,
                            url: rowUrl || null
                        });
                    }
                } catch (eall) {}
                return out;
            }

            function resolveTrackUrlFromRow(trackEl, pos1based, ldUrlsByPosition) {
                var trackUrl = '';
                try {
                    if (ldUrlsByPosition && pos1based && ldUrlsByPosition[pos1based]) {
                        trackUrl = ldUrlsByPosition[pos1based];
                    }
                } catch (e0) {}
                if (!trackUrl) {
                    var linkEl = trackEl.querySelector('a[href*="/track/"]');
                    if (!linkEl) linkEl = trackEl.querySelector('.info a[href*="track"]');
                    if (linkEl) {
                        var href = linkEl.getAttribute('href') || '';
                        if (href.indexOf('/track/') !== -1) {
                            try {
                                trackUrl = new URL(href, window.location.href).href.split('#')[0].split('?')[0];
                            } catch (e1) {
                                trackUrl = href.split('#')[0].split('?')[0];
                            }
                        }
                    }
                }
                return trackUrl;
            }

            function resolveTrackinfoArray() {
                try {
                    if (window.TralbumData && window.TralbumData.trackinfo && window.TralbumData.trackinfo.length) {
                        return window.TralbumData.trackinfo;
                    }
                } catch (e0) {}
                try {
                    var blobEl = document.querySelector('#TralbumPage[data-blob]') ||
                        document.querySelector('#pagedata[data-blob]') ||
                        document.querySelector('[data-blob][id*="Tralbum"]');
                    if (blobEl && blobEl.getAttribute('data-blob')) {
                        var blob = JSON.parse(blobEl.getAttribute('data-blob'));
                        if (blob && blob.trackinfo && blob.trackinfo.length) return blob.trackinfo;
                        if (blob && blob.current && blob.current.trackinfo && blob.current.trackinfo.length) {
                            return blob.current.trackinfo;
                        }
                    }
                } catch (e1) {}
                try {
                    var jsonScripts = document.querySelectorAll('script[type="application/json"], script[type="text/json"]');
                    for (var si = 0; si < jsonScripts.length; si++) {
                        var raw = (jsonScripts[si].textContent || '').trim();
                        if (!raw) continue;
                        try {
                            var parsed = JSON.parse(raw);
                            if (parsed && parsed.trackinfo && parsed.trackinfo.length) return parsed.trackinfo;
                        } catch (e2) {}
                    }
                } catch (e3) {}
                return null;
            }

            function buildTracksFromTrackinfo(tiArr, ldUrlsByPosition) {
                var built = [];
                if (!tiArr || !tiArr.length) return built;
                for (var idx = 0; idx < tiArr.length; idx++) {
                    var tiRow = tiArr[idx];
                    if (!tiRow) continue;
                    var rawT = (tiRow.title || tiRow.track_title || '').trim();
                    var cleanedT = cleanTrackTitle(rawT) || ('Track ' + (idx + 1));
                    var pos1 = idx + 1;
                    var dur = tiRow.duration || tiRow.length || '';
                    var playable = false;
                    try {
                        var f = tiRow.file;
                        if (f && typeof f === 'object') {
                            for (var fk in f) { if (f.hasOwnProperty(fk) && f[fk]) { playable = true; break; } }
                        }
                        if (!playable && tiRow.streaming_url) playable = true;
                        if (!playable && tiRow.streaming !== 0 && tiRow.streaming !== false && f) playable = true;
                        if (tiRow.streaming === 0 || tiRow.streaming === false) playable = false;
                    } catch (ePlay) { playable = false; }
                    var rowUrl = '';
                    try {
                        rowUrl = resolveTrackUrlFromRow(null, pos1, ldUrlsByPosition || {}) || '';
                    } catch (eUrl) { rowUrl = ''; }
                    built.push({
                        index: idx,
                        title: cleanedT,
                        dataNum: String(pos1),
                        isPlayable: playable,
                        duration: dur,
                        trackInfo: null,
                        url: rowUrl || null
                    });
                }
                return built;
            }
            
            var tracks = [];
            // Use the same method as nano mode - find tracks via #tracklist
            var tracklist = document.querySelector('#tracklist');
            
            // Single-track fallback: many Bandcamp /track/ pages don't have a #tracklist
            var isSingleTrackPage = (window.location.pathname && window.location.pathname.indexOf('/track/') !== -1) ||
                                   (window.location.href && window.location.href.indexOf('/track/') !== -1);
            if (!tracklist && isSingleTrackPage) {
                function getSingleTrackTitle() {
                    try {
                        // Prefer TralbumData (most reliable if present)
                        if (window.TralbumData && window.TralbumData.trackinfo && window.TralbumData.trackinfo.length > 0) {
                            var ti = window.TralbumData.trackinfo[0];
                            return (ti && (ti.title || ti.track_title)) ? (ti.title || ti.track_title) : '';
                        }
                    } catch (e) {}
                    
                    // DOM fallbacks (Bandcamp pages vary)
                    var el = document.querySelector('h2.trackTitle, .trackTitle, #name-section h2, #name-section .trackTitle');
                    if (el && el.textContent) return el.textContent.trim();
                    
                    // Meta fallback: "Track Name, by Artist"
                    var og = document.querySelector('meta[property="og:title"]');
                    if (og && og.content) {
                        var t = og.content.trim();
                        var commaBy = t.split(', by ');
                        return commaBy[0] ? commaBy[0].trim() : t;
                    }
                    return '';
                }
                function getSingleTrackDuration() {
                    var durEl = document.querySelector('#player .duration-text, .duration-text, .progress-container .duration-text, span.duration-text');
                    if (durEl) {
                        var t = (durEl.textContent || '').trim();
                        if (t && (t.indexOf(':') !== -1 || /^[\\d:\\.]+$/.test(t))) return t;
                    }
                    return null;
                }
                
                var rawSt = getSingleTrackTitle();
                var cleanedSt = cleanTrackTitle(rawSt);
                var singleTitle = cleanedSt;
                var placeholder = false;
                if (!singleTitle) {
                    singleTitle = 'Track 1';
                    placeholder = true;
                }
                var singleDuration = getSingleTrackDuration();
                var pageTrackUrl = '';
                try {
                    pageTrackUrl = String(window.location.href || '').split('#')[0].split('?')[0];
                } catch (eu) { pageTrackUrl = ''; }
                var singlePlayable = true;
                try {
                    if (window.TralbumData && window.TralbumData.trackinfo && window.TralbumData.trackinfo.length > 0) {
                        var sti = window.TralbumData.trackinfo[0];
                        if (sti) {
                            if (sti.file) {
                                singlePlayable = true;
                            } else if (sti.streaming === 0 || sti.streaming === false) {
                                singlePlayable = false;
                            } else if (!sti.streaming) {
                                singlePlayable = false;
                            }
                            if (!singleDuration && (sti.duration || sti.length)) {
                                singleDuration = sti.duration || sti.length;
                            }
                        }
                    }
                } catch (ePlay) {}
                if (singleDuration === '00:00' || singleDuration === '0:00' ||
                    singleDuration === '00:01' || singleDuration === '0:01') {
                    singlePlayable = false;
                }
                
                tracks.push({
                    index: 0,
                    title: singleTitle,
                    dataNum: '1',
                    isPlayable: singlePlayable,
                    duration: singleDuration,
                    placeholder: placeholder,
                    url: pageTrackUrl
                });
                return tracks;
            }
            // Album fallback when #tracklist is absent (mobile / Vue layouts)
            if (!tracklist && !isSingleTrackPage) {
                try {
                    var tiArr = resolveTrackinfoArray();
                    if (tiArr && tiArr.length) {
                        var ldUrlsAlbum = buildTrackUrlsByPositionFromJsonLd();
                        tracks = buildTracksFromTrackinfo(tiArr, ldUrlsAlbum);
                        if (tracks.length) return tracks;
                    }
                } catch (eTralbum) {}
                try {
                    var ldTracks = buildTracksFromJsonLd();
                    if (ldTracks && ldTracks.length) return ldTracks;
                } catch (eLd) {}
            }
            if (tracklist) {
                var ldUrlsByPosition = buildTrackUrlsByPositionFromJsonLd();
                // Get all tracks - same selectors as nano mode uses
                var trackElements = tracklist.querySelectorAll('li.track.playable, li.track.has-audio, li.track');
                
                trackElements.forEach(function(trackEl, index) {
                    // Get track number from data-num attribute if available
                    var trackNum = trackEl.getAttribute('data-num');
                    var trackIndex = trackNum ? parseInt(trackNum) - 1 : index; // data-num is 1-based
                    
                    // Get track title - look for .info div first (same as nano mode)
                    var infoDiv = trackEl.querySelector('.info');
                    var title = null;
                    try {
                        if (window.TralbumData && window.TralbumData.trackinfo && window.TralbumData.trackinfo.length > trackIndex) {
                            var ti = window.TralbumData.trackinfo[trackIndex];
                            var emb = ti && (ti.title || ti.track_title);
                            if (emb && String(emb).trim()) {
                                title = cleanTrackTitle(String(emb).trim());
                            }
                        }
                    } catch (e) {}
                    
                    if (infoDiv && (!title || title.length === 0)) {
                        // Get title from .info div - look for title span or text (same as nano mode)
                        var titleSpan = infoDiv.querySelector('.title, span.title, a.title');
                        if (titleSpan) {
                            title = titleSpan.textContent.trim();
                            title = cleanTrackTitle(title);
                        } else {
                            // Get text from info div, but exclude time/duration (same as nano mode)
                            var infoText = infoDiv.textContent.trim();
                            title = cleanTrackTitle(infoText);
                        }
                    }
                    
                    // Fallback: look for .track-title or similar (same as nano mode)
                    if (!title || title.length === 0) {
                        var titleEl = trackEl.querySelector('.track-title, .track_title, .title');
                        if (titleEl) {
                            title = titleEl.textContent.trim();
                            title = cleanTrackTitle(title);
                        }
                    }
                    
                    // Fallback: get text from track element, clean it up (same as nano mode)
                    if (!title || title.length === 0) {
                        var clone = trackEl.cloneNode(true);
                        var playBtn = clone.querySelector('.playbutton, button');
                        if (playBtn) playBtn.remove();
                        // Remove time elements if they exist
                        var timeEls = clone.querySelectorAll('.time, .duration, [class*="time"], [class*="duration"]');
                        timeEls.forEach(function(el) { el.remove(); });
                        title = clone.textContent.trim();
                        title = cleanTrackTitle(title);
                    }
                    
                    // Final fallback
                    if (!title || title.length === 0) {
                        title = 'Track ' + (trackIndex + 1);
                    }
                    
                    // DEBUG: Log title extraction for debugging
                    console.log('Tracklist Widget - Track ' + trackIndex + ': Extracted title = "' + title + '"');
                    
                    // Check if track is playable
                    var isPlayable = false;
                    var playStatus = trackEl.querySelector('.play_status');
                    if (!playStatus) {
                        var playCol = trackEl.querySelector('td.play-col, .play-col');
                        if (playCol) {
                            playStatus = playCol.querySelector('.play_status');
                        }
                    }
                    if (playStatus) {
                        isPlayable = !playStatus.classList.contains('disabled');
                    } else {
                        // Only .playable means streamable; .has-audio alone can be video/unplayable (e.g. Fugazi Albini)
                        isPlayable = trackEl.classList.contains('playable');
                    }
                    
                    // Get duration if available - specifically look for .duration class element
                    var duration = null;
                    // First try to find the .duration element specifically (as user mentioned)
                    var durationEl = trackEl.querySelector('time.duration, .duration');
                    if (durationEl) {
                        var timeText = durationEl.textContent.trim();
                        // Only use if it looks like a time (contains colon or is a short number)
                        if (timeText.indexOf(':') !== -1 || (timeText.length <= 10 && /^[\d:\.]+$/.test(timeText))) {
                            duration = timeText;
                        }
                    }
                    // Fallback: look for other time elements if .duration not found
                    if (!duration) {
                        var timeEl = trackEl.querySelector('.time:not(.duration), .track-length, [class*="time"]:not([class*="title"]):not(.duration)');
                        if (timeEl) {
                            var timeText = timeEl.textContent.trim();
                            // Only use if it looks like a time (contains colon or is a short number)
                            if (timeText.indexOf(':') !== -1 || (timeText.length <= 10 && /^[\d:\.]+$/.test(timeText))) {
                                duration = timeText;
                            }
                        }
                    }
                    
                    // Extract track info from info-expando if available
                    var trackInfo = null;
                    var infoExpando = trackEl.querySelector('.info-expando');
                    if (infoExpando) {
                        // Get all section elements with content
                        var sections = infoExpando.querySelectorAll('section');
                        var infoParts = [];
                        sections.forEach(function(section) {
                            // Get heading (h5) if present
                            var heading = section.querySelector('h5');
                            var headingText = heading ? heading.textContent.trim() : '';
                            
                            // Get paragraph content
                            var paragraphs = section.querySelectorAll('p');
                            paragraphs.forEach(function(p) {
                                var pText = p.innerHTML.trim(); // Use innerHTML to preserve <br> tags
                                if (pText) {
                                    if (headingText && headingText !== 'CREDITS') {
                                        infoParts.push(headingText + ': ' + pText);
                                    } else {
                                        infoParts.push(pText);
                                    }
                                }
                            });
                        });
                        
                        if (infoParts.length > 0) {
                            // Join parts with double newline for separation, preserve <br> tags
                            trackInfo = infoParts.join('\\n\\n');
                        }
                    }

                    var pos1based = trackNum ? parseInt(String(trackNum), 10) : (trackIndex + 1);
                    if (isNaN(pos1based) || pos1based < 1) pos1based = trackIndex + 1;
                    var trackUrl = resolveTrackUrlFromRow(trackEl, pos1based, ldUrlsByPosition);
                    
                    tracks.push({
                        index: trackIndex,
                        title: title,
                        dataNum: trackNum,
                        isPlayable: isPlayable,
                        duration: duration,
                        trackInfo: trackInfo,
                        url: trackUrl || null
                    });
                });
            }
            return tracks;
        })();
        """

# Single-track (/track/) pages: restart playback from the beginning (shared by playlist, regular/nano track menus, tracklist)
RESTART_SINGLE_TRACK_JS = """
(function() {
    var audioElement = document.querySelector('audio');
    if (audioElement) {
        audioElement.currentTime = 0;
        if (audioElement.paused) {
            audioElement.play();
        }
    }
})();
"""


def track_numbers_from_extracted_tracklist(tracks):
    """Ordered 1-based track numbers from ``TRACKLIST_EXTRACT_JS`` / ``fetch_bandcamp_tracklist_from_page`` results.

    Mirrors the old shuffle helper JS that walked ``#tracklist li.track`` and used ``data-num`` or index+1.
    """
    if not tracks or not isinstance(tracks, list):
        return []
    out = []
    for t in tracks:
        if not isinstance(t, dict):
            continue
        dn = t.get("dataNum")
        if dn is not None and str(dn).strip() != "":
            try:
                out.append(int(dn))
                continue
            except (ValueError, TypeError):
                pass
        idx = t.get("index", 0)
        try:
            out.append(int(idx) + 1)
        except (ValueError, TypeError):
            out.append(len(out) + 1)
    return out


def tracklist_result_is_placeholder(tracks):
    """True when single-track /track/ extract used the title fallback before TralbumData/DOM was ready."""
    if not tracks or not isinstance(tracks, list) or len(tracks) != 1:
        return False
    t = tracks[0]
    if not isinstance(t, dict):
        return False
    return bool(t.get("placeholder"))


def album_track_play_click_js(data_num, track_index):
    """JavaScript IIFE: play an album track by clicking ``.info`` (data-num match, else list index).

    Shared by regular tracklist, track menu, playlist tracks tab, and nano track menu so DOM logic stays in one place.
    """
    try:
        ti = int(track_index)
    except (TypeError, ValueError):
        ti = 0
    if data_num is None or data_num == "":
        dn_js = "null"
    else:
        dn_js = json.dumps(str(data_num))
    return f"""
        (function() {{
            var tracklist = document.querySelector('#tracklist');
            if (!tracklist) {{
                return;
            }}
            var targetTrack = null;
            var dataNum = {dn_js};
            if (dataNum !== null && dataNum !== undefined) {{
                targetTrack = tracklist.querySelector('li.track[data-num="' + String(dataNum) + '"]');
            }}
            if (!targetTrack) {{
                var tracks = tracklist.querySelectorAll('li.track');
                if (tracks.length > {ti}) {{
                    targetTrack = tracks[{ti}];
                }}
            }}
            if (targetTrack) {{
                var infoDiv = targetTrack.querySelector('.info');
                if (infoDiv) {{
                    infoDiv.click();
                }} else {{
                    targetTrack.click();
                }}
            }}
        }})();
        """
