local Utf8Proc = require("ffi/utf8proc")
local util = require("util")

local Context = {}

Context.MODE_SENTENCE = "sentence"
Context.MODE_SURROUNDING = "surrounding"
Context.MODE_PARAGRAPH = "paragraph"

local sentence_end = {
    ["."] = true,
    ["!"] = true,
    ["?"] = true,
    ["。"] = true,
    ["．"] = true,
    ["！"] = true,
    ["？"] = true,
    ["؟"] = true,
    ["۔"] = true,
}

-- A line made only of ASCII punctuation/spaces and symbols from U+2000-U+27FF
-- (general punctuation, arrows, shapes, dingbats) is a book decoration such
-- as "↔" or "❦", not part of the sentence.
local function isDecorationLine(line)
    local stripped = line:gsub("[%s%p]", ""):gsub("\226[\128-\159][\128-\191]", "")
    return stripped == ""
end

function Context.stripDecorations(text)
    if not text then return nil end
    local lines = {}
    for line in (text .. "\n"):gmatch("(.-)\n") do
        table.insert(lines, line)
    end
    while #lines > 0 and isDecorationLine(lines[1]) do
        table.remove(lines, 1)
    end
    while #lines > 0 and isDecorationLine(lines[#lines]) do
        table.remove(lines)
    end
    return table.concat(lines, "\n")
end

local function cleanupText(text)
    if not text then return nil end
    text = text:gsub("\r\n", "\n"):gsub("\r", "\n")
    -- "↔" is the link to a bilingual book's translation, not part of the text.
    text = text:gsub("[ \t]*\226\134\148", "")
    text = text:gsub("[ \t]+", " ")
    text = text:gsub(" *\n+ *", "\n")
    text = Context.stripDecorations(text)
    text = util.trim(text)
    if text == "" then return nil end
    return text
end

Context.cleanupText = cleanupText

-- True when the text after position i goes on with a lowercase word (also
-- after a dash): then the mark at i does not end the sentence, as in the
-- dialogue "—¡Ta, ta! —dijo el cura—."
local DASHES = { ["—"] = true, ["–"] = true, ["-"] = true }
local function continuesInLowercase(chars, i)
    local j = i + 1
    while chars[j] == " " do j = j + 1 end
    if j == i + 1 then return false end -- no space: not a sentence end anyway
    if DASHES[chars[j]] then
        j = j + 1
        while chars[j] == " " do j = j + 1 end
    end
    local c = chars[j]
    if not c then return false end
    -- A letter that changes when uppercased is a lowercase letter.
    return Utf8Proc.uppercase_dumb(c) ~= c
end

-- A paragraph break also ends a sentence: a line ending in ":" before a
-- dialogue paragraph must not pull that paragraph in.
local function findStartAfterSentence(chars, wanted_count)
    local count = 0
    for i = #chars, 1, -1 do
        if (sentence_end[chars[i]] and not continuesInLowercase(chars, i)) or chars[i] == "\n" then
            count = count + 1
            if count >= wanted_count then
                return i + 1, count
            end
        end
    end
    return 1, count
end

local function findEndAtSentence(chars, wanted_count)
    local count = 0
    for i = 1, #chars do
        if chars[i] == "\n" and i > 1 then
            count = count + 1
            if count >= wanted_count then
                return i - 1, count
            end
        elseif sentence_end[chars[i]] and not continuesInLowercase(chars, i) then
            count = count + 1
            if count >= wanted_count then
                return i, count
            end
        end
    end
    return #chars, count
end

local function findStartAfterParagraph(text)
    if not text then return 1, false end
    local start
    local pos = 1
    while true do
        local s, e = text:find("\n%s*\n", pos)
        if not s then break end
        start = e + 1
        pos = e + 1
    end
    return start or 1, start ~= nil
end

local function findEndBeforeParagraph(text)
    if not text then return 0, false end
    local s = text:find("\n%s*\n")
    if s then
        return s - 1, true
    end
    return #text, false
end

function Context.contextFromParts(prev_context, selected_text, next_context, mode)
    selected_text = cleanupText(selected_text)
    if not selected_text then return nil end

    prev_context = prev_context or ""
    next_context = next_context or ""

    -- Returns the context, whether a boundary was found on either side, and
    -- on each side.
    if mode == Context.MODE_PARAGRAPH then
        local start_idx, found_start = findStartAfterParagraph(prev_context)
        local end_idx, found_end = findEndBeforeParagraph(next_context)
        local before = prev_context:sub(start_idx)
        local after = next_context:sub(1, end_idx)
        return cleanupText(before .. selected_text .. after), found_start or found_end, found_start, found_end
    else
        local sentence_count = mode == Context.MODE_SURROUNDING and 2 or 1
        local prev_chars = util.splitToChars(prev_context)
        local next_chars = util.splitToChars(next_context)
        local start_idx, prev_count = findStartAfterSentence(prev_chars, sentence_count)
        local end_idx, next_count = findEndAtSentence(next_chars, sentence_count)
        local before = table.concat(prev_chars, "", start_idx)
        local after = table.concat(next_chars, "", 1, end_idx)
        local found_start, found_end = prev_count >= sentence_count, next_count >= sentence_count
        return cleanupText(before .. selected_text .. after), found_start or found_end, found_start, found_end
    end
end

local function getSelectedWordContext(highlight, size)
    if not highlight or not highlight.getSelectedWordContext then return end
    local ok, prev_context, next_context = pcall(highlight.getSelectedWordContext, highlight, size)
    if ok then
        return prev_context, next_context
    end
end

function Context.extract(ui, word, mode)
    local highlight = ui and ui.highlight
    local selected = highlight and highlight.selected_text
    local selected_text = selected and selected.text and util.cleanupSelectedText(selected.text) or word
    if not selected_text or selected_text == "" then
        selected_text = word
    end

    if mode == Context.MODE_SENTENCE
            and selected and selected.pos0 and selected.pos1
            and ui.document and ui.document.extendXPointersToSentenceSegment then
        local ok, extended = pcall(ui.document.extendXPointersToSentenceSegment,
            ui.document, selected.pos0, selected.pos1)
        if ok and extended and extended.text then
            local context = cleanupText(extended.text)
            if context then
                return context, "crengine_sentence", nil, nil, selected_text
            end
        end
    end

    local size = 25
    local max_size = mode == Context.MODE_PARAGRAPH and 800 or 400
    local best_context, prev_context, next_context
    local last_prev, last_next
    while size <= max_size do
        prev_context, next_context = getSelectedWordContext(highlight, size)
        local context, _, found_start, found_end =
            Context.contextFromParts(prev_context, selected_text, next_context, mode)
        best_context = context
        -- A side is done when it reached its boundary, or when a bigger window
        -- brought no more text (start or end of the book). Both sides must be
        -- done: the start of a sentence is often near while its end is far.
        local start_done = found_start or (prev_context or "") == (last_prev or false)
        local end_done = found_end or (next_context or "") == (last_next or false)
        if best_context and start_done and end_done then
            break
        end
        last_prev, last_next = prev_context or "", next_context or ""
        size = size * 2
    end

    return best_context, mode == Context.MODE_PARAGRAPH and "word_window_paragraph" or "word_window_sentence",
        prev_context, next_context, selected_text
end

function Context.modeLabel(mode, _)
    if mode == Context.MODE_SURROUNDING then
        return _("sentence and neighbours")
    elseif mode == Context.MODE_PARAGRAPH then
        return _("paragraph")
    end
    return _("sentence")
end

function Context.nextMode(mode)
    if mode == Context.MODE_SENTENCE or mode == nil then
        return Context.MODE_SURROUNDING
    elseif mode == Context.MODE_SURROUNDING then
        return Context.MODE_PARAGRAPH
    end
    return Context.MODE_SENTENCE
end

return Context
