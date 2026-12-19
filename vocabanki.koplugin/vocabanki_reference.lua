--[[--
Finds the published translation of the paragraph a lookup was made in, for
bilingual EPUBs made by the bitextual tool: each source paragraph ends with a
noteref link (class "bitextual-note-ref", shown as "↔") to a footnote that
holds its translation.

Works from the selection's XPointer: starting at the element holding the
selected text, it walks up until it finds such a link, so it handles books
where paragraphs are <p> elements as well as books where they are <span>s
separated by <br/> inside one big element.
]]

local Reference = {}

-- "bitextual-note-ref" in current bitextual versions, "note-ref" in the
-- first ones: both end in "note-ref" inside the class attribute.
local NOTEREF_PATTERN = '<a%s[^>]-class="[^"]-note%-ref[^"]-"[^>]->.-</a>'
local MAX_LEVELS = 3
local MAX_CHARS = 3000

local function plainText(html)
    local text = html:gsub("<[^>]+>", " ")
    text = text:gsub("&nbsp;", " "):gsub("&lt;", "<"):gsub("&gt;", ">"):gsub("&quot;", '"')
        :gsub("&#39;", "'"):gsub("&amp;", "&")
    return (text:gsub("%s+", " "):gsub("^ ", ""):gsub(" $", ""))
end

-- "/a/b[2]/text().5" -> "/a/b[2]"; "/a/b[2]" -> "/a"
local function parentXPointer(xp)
    local without_text = xp:match("^(.*)/text%(%)") or xp:match("^(.*)%.%d+$")
    if without_text and without_text ~= xp then return without_text end
    return xp:match("^(.*)/[^/]+$")
end

--[[--
Splits an element's HTML at each bitextual noteref. Returns a list of
{ text = source text before the link, href = link target }.
]]
function Reference.segments(html)
    local segments = {}
    local start = 1
    while true do
        local s, e = html:find(NOTEREF_PATTERN, start)
        if not s then break end
        local anchor = html:sub(s, e)
        local href = anchor:match('href="([^"]*)"')
        if href then
            table.insert(segments, { text = plainText(html:sub(start, s - 1)), href = href })
        end
        start = e + 1
    end
    return segments
end

local function chooseSegment(segments, selected_text)
    if #segments == 1 then return segments[1] end
    local needle = selected_text and selected_text:lower()
    if needle and needle ~= "" then
        for _, segment in ipairs(segments) do
            if segment.text:lower():find(needle, 1, true) then
                return segment
            end
        end
    end
    -- The text is not in any segment before a link: it sits after the last one.
    return nil
end

local function cleanTranslation(text)
    if not text then return nil end
    text = text:gsub("%s*Back%s*$", ""):gsub("%s*↩%s*$", "")
    text = text:gsub("^%s+", ""):gsub("%s+$", "")
    if text == "" then return nil end
    if #text > MAX_CHARS then
        text = text:sub(1, MAX_CHARS):gsub("[^ ]*$", "") .. "…"
    end
    return text
end

-- bitextual-epub marks machine-made translations (its --translate mode).
local MACHINE_CLASS = "bitextual%-machine%-translation"

--[[--
Returns the translation for the paragraph holding the selection, the
paragraph's own text, and "machine" when the translation is machine-made;
or nil.
@param document a CreDocument
@string pos0 XPointer of the selection start
@string selected_text the looked-up text, to pick among several paragraphs
]]
function Reference.fromSelection(document, pos0, selected_text)
    if type(pos0) ~= "string" or not document or not document.getHTMLFromXPointer then
        return nil
    end
    local xp = parentXPointer(pos0)
    for _ = 1, MAX_LEVELS do
        if not xp or xp == "" then return nil end
        local html = document:getHTMLFromXPointer(xp, 0x0, false)
        if html and html:find(NOTEREF_PATTERN) then
            local segment = chooseSegment(Reference.segments(html), selected_text)
            if not segment then return nil end
            local translation = cleanTranslation(document:getTextFromXPointer(segment.href))
            if not translation then return nil end
            local note_html = document:getHTMLFromXPointer(segment.href, 0x0, false)
            local kind = note_html and note_html:find(MACHINE_CLASS) and "machine" or nil
            return translation, cleanTranslation(segment.text), kind
        end
        xp = parentXPointer(xp)
    end
    return nil
end

local MAX_PARAGRAPH_CHARS = 1500

--[[--
Returns the text of the paragraph holding the selection (its final block),
cut to a window around the selected text when the block is very long.
Used to have the paragraph machine-translated when the book has no
published translation.
]]
function Reference.paragraphText(document, pos0, selected_text)
    if type(pos0) ~= "string" or not document or not document.getHTMLFromXPointer then
        return nil
    end
    local html = document:getHTMLFromXPointer(pos0, 0x0, true)
    if not html then return nil end
    local text = plainText(html:gsub(NOTEREF_PATTERN, ""))
    if text == "" then return nil end
    if #text > MAX_PARAGRAPH_CHARS then
        local at = selected_text and text:lower():find(selected_text:lower(), 1, true) or 1
        local first = math.max(1, at - math.floor(MAX_PARAGRAPH_CHARS / 2))
        -- Snap to word boundaries so no UTF-8 character is cut in half.
        local window = text:sub(first, first + MAX_PARAGRAPH_CHARS)
        window = window:gsub("^[^ ]* ", ""):gsub(" [^ ]*$", "")
        text = "…" .. window .. "…"
    end
    return text
end

Reference.parentXPointer = parentXPointer

return Reference
