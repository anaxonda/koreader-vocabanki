--[[--
Occurrence store and Anki TSV export for the vocabanki plugin.

Each dictionary lookup becomes one occurrence row (word, book, context). The
rows live in their own database, so neither a KOReader update nor the
vocabulary builder's sync logic can touch them.
]]

local DataStorage = require("datastorage")
local SQ3 = require("lua-ljsqlite3/init")
local logger = require("logger")
local md5 = require("ffi/sha2").md5
local util = require("util")

local DB = {
    path = DataStorage:getSettingsDir() .. "/vocabanki.sqlite3",
    vocabbuilder_path = DataStorage:getSettingsDir() .. "/vocabulary_builder.sqlite3",
}

local SCHEMA = [[
    CREATE TABLE IF NOT EXISTS occurrence (
        occurrence_id    TEXT PRIMARY KEY,
        word             TEXT NOT NULL,
        book_title       TEXT,
        create_time      INTEGER NOT NULL,
        update_time      INTEGER NOT NULL,
        context_mode     TEXT,
        context_method   TEXT,
        context          TEXT,
        highlight        TEXT,
        prev_context     TEXT,
        next_context     TEXT,
        source_path      TEXT,
        source_location  TEXT,
        origin           TEXT NOT NULL DEFAULT 'lookup',
        -- Published translation of the paragraph (bilingual EPUBs), if any.
        reference_translation TEXT,
        reference_source TEXT,
        -- "machine" when that translation is machine-made (bitextual-epub --translate).
        reference_kind   TEXT,
        -- The paragraph, and whether to machine-translate it when there is
        -- no published translation (the setting at lookup time).
        paragraph        TEXT,
        author           TEXT,
        chapter          TEXT,
        chapter_percent  INTEGER,
        book_percent     INTEGER,
        page             TEXT,
        translate_paragraph INTEGER NOT NULL DEFAULT 0,
        -- 1 when the vocabulary builder was recording at lookup time: such
        -- rows disappear from the export once the word is removed there.
        follows_vocabbuilder INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX IF NOT EXISTS occurrence_create_time_index ON occurrence(create_time);
    CREATE INDEX IF NOT EXISTS occurrence_word_index ON occurrence(word);
]]

local TSV_COLUMNS = {
    "occurrence_id", "word", "highlight", "context", "book_title",
    "context_mode", "context_method", "created_at", "updated_at",
    "source_path", "source_location", "origin", "reference_translation", "reference_source",
    "paragraph", "translate_paragraph", "author", "chapter", "chapter_percent", "book_percent", "page",
    "reference_kind",
}

local migrated_paths = {}

function DB:open()
    local conn = SQ3.open(self.path)
    conn:exec(SCHEMA)
    if not migrated_paths[self.path] then
        -- Databases created before these columns existed.
        local columns = {}
        local info = conn:exec("PRAGMA table_info(occurrence);")
        for _, name in ipairs(info and info.name or {}) do
            columns[name] = true
        end
        local added = {
            reference_translation = "TEXT",
            reference_source = "TEXT",
            paragraph = "TEXT",
            translate_paragraph = "INTEGER NOT NULL DEFAULT 0",
            author = "TEXT",
            chapter = "TEXT",
            chapter_percent = "INTEGER",
            book_percent = "INTEGER",
            page = "TEXT",
            reference_kind = "TEXT",
        }
        for column, ddl in pairs(added) do
            if not columns[column] then
                conn:exec("ALTER TABLE occurrence ADD COLUMN " .. column .. " " .. ddl .. ";")
            end
        end
        migrated_paths[self.path] = true
    end
    return conn
end

function DB.makeOccurrenceId(entry)
    return md5(table.concat({
        entry.word or "",
        entry.book_title or "",
        tostring(entry.time or ""),
        entry.context or "",
        entry.source_path or "",
        entry.source_location or "",
    }, "\31"))
end

-- SQLite integers come back as LuaJIT int64 cdata, which tostring() renders
-- with an "LL" suffix.
local function plain(value)
    if type(value) == "cdata" then
        return tostring(tonumber(value))
    end
    return value
end

local function tsvField(value)
    value = plain(value)
    value = value ~= nil and tostring(value) or ""
    value = value:gsub("\r\n", "\n"):gsub("\r", "\n")
    value = value:gsub("\t", " ")
    value = value:gsub("\n", "<br>")
    return value
end

--- Inserts one occurrence. Pass an open connection to batch many inserts
--- in one transaction (one open/close per row is slow on e-reader storage).
function DB:insertOccurrence(entry, shared_conn)
    if not entry or not entry.word or entry.word == "" then return end
    entry.time = entry.time or os.time()
    entry.occurrence_id = entry.occurrence_id or self.makeOccurrenceId(entry)
    local conn = shared_conn or self:open()
    local stmt = conn:prepare([[
        INSERT OR IGNORE INTO occurrence
            (occurrence_id, word, book_title, create_time, update_time,
             context_mode, context_method, context, highlight, prev_context,
             next_context, source_path, source_location, origin, follows_vocabbuilder,
             reference_translation, reference_source, paragraph, translate_paragraph,
             author, chapter, chapter_percent, book_percent, page, reference_kind)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
    ]])
    stmt:bind(entry.occurrence_id, entry.word, entry.book_title, entry.time, entry.time,
        entry.context_mode, entry.context_method, entry.context, entry.highlight,
        entry.prev_context, entry.next_context, entry.source_path, entry.source_location,
        entry.origin or "lookup", entry.follows_vocabbuilder and 1 or 0,
        entry.reference_translation, entry.reference_source, entry.paragraph,
        entry.translate_paragraph and 1 or 0,
        entry.author, entry.chapter, entry.chapter_percent, entry.book_percent, entry.page,
        entry.reference_kind)
    stmt:step()
    stmt:close()
    if not shared_conn then conn:close() end
    return entry.occurrence_id
end

function DB:count()
    local conn = self:open()
    local n = conn:rowexec("SELECT count(*) FROM occurrence;")
    conn:close()
    return tonumber(n) or 0
end

local function vocabbuilderAvailable(self)
    return util.fileExists(self.vocabbuilder_path)
end

local function hasTable(conn, schema, name)
    local n = conn:rowexec(string.format(
        "SELECT count(*) FROM %s.sqlite_master WHERE type = 'table' AND name = '%s';", schema, name))
    return (tonumber(n) or 0) > 0
end

--[[--
Creates occurrences for vocabulary builder words that have none, rebuilding
the context from the saved words around the lookup. This covers lookups made
while this plugin was missing or disabled. Only words looked up at or after
`since` (a timestamp) and saved with some context are taken, so older history
does not flood Anki. Idempotent. With count_only, only counts them.
]]
function DB:backfillFromVocabBuilder(Context, context_mode, since, count_only)
    if not vocabbuilderAvailable(self) then return 0 end
    local conn = self:open()
    conn:exec(string.format("ATTACH '%s' AS vb;", self.vocabbuilder_path:gsub("'", "''")))
    if not hasTable(conn, "vb", "vocabulary") then
        conn:exec("DETACH vb;")
        conn:close()
        return 0
    end
    local rows = conn:exec(string.format([[
        SELECT v.word, t.name AS book_title, v.create_time, v.prev_context, v.next_context, v.highlight
        FROM vb.vocabulary AS v
        LEFT JOIN vb.title AS t ON t.id = v.title_id
        WHERE v.word NOT IN (SELECT word FROM occurrence)
          AND v.create_time >= %d
          AND (ifnull(v.prev_context, '') != '' OR ifnull(v.next_context, '') != '')
        ORDER BY v.create_time;
    ]], tonumber(since) or 0))
    conn:exec("DETACH vb;")
    if not rows then
        conn:close()
        return 0
    end
    if count_only then -- how many would be added, without adding them
        conn:close()
        return #rows.word
    end

    local count = 0
    conn:exec("BEGIN;")
    for i = 1, #rows.word do
        local word = rows.word[i]
        local selected = rows.highlight[i] or word
        local context = Context.contextFromParts(rows.prev_context[i], selected, rows.next_context[i], context_mode)
        local inserted = self:insertOccurrence({
            word = word,
            book_title = rows.book_title[i],
            time = tonumber(rows.create_time[i]),
            context = context,
            context_mode = context_mode,
            context_method = "vocabbuilder_backfill",
            highlight = selected ~= word and selected or nil,
            prev_context = rows.prev_context[i],
            next_context = rows.next_context[i],
            origin = "backfill",
            follows_vocabbuilder = true,
        }, conn)
        if inserted then count = count + 1 end
    end
    conn:exec("COMMIT;")
    conn:close()
    return count
end

--[[--
Writes all occurrences to a TSV file, atomically. When follow_deletes is set,
occurrences recorded alongside the vocabulary builder are left out once their
word has been removed from it.
]]
function DB:exportTSV(path, follow_deletes)
    local dir = util.splitFilePathName(path)
    if dir and dir ~= "" then
        local ok, err = util.makePath(dir)
        if not ok then return nil, err end
    end
    local conn = self:open()
    local where = ""
    if follow_deletes and vocabbuilderAvailable(self) then
        conn:exec(string.format("ATTACH '%s' AS vb;", self.vocabbuilder_path:gsub("'", "''")))
        if hasTable(conn, "vb", "vocabulary") then
            where = "WHERE follows_vocabbuilder = 0 OR word IN (SELECT word FROM vb.vocabulary)"
        end
    end
    local results = conn:exec(string.format([[
        SELECT occurrence_id, word, highlight, context, book_title, context_mode,
               context_method, create_time, update_time, source_path, source_location, origin,
               reference_translation, reference_source, paragraph, translate_paragraph,
               author, chapter, chapter_percent, book_percent, page, reference_kind
        FROM occurrence %s
        ORDER BY create_time, occurrence_id;
    ]], where))
    conn:close()

    local lines = { table.concat(TSV_COLUMNS, "\t") }
    local n = results and #results.occurrence_id or 0
    for i = 1, n do
        table.insert(lines, table.concat({
            tsvField(results.occurrence_id[i]),
            tsvField(results.word[i]),
            tsvField(results.highlight[i]),
            tsvField(results.context[i]),
            tsvField(results.book_title[i]),
            tsvField(results.context_mode[i]),
            tsvField(results.context_method[i]),
            tsvField(results.create_time[i]),
            tsvField(results.update_time[i]),
            tsvField(results.source_path[i]),
            tsvField(results.source_location[i]),
            tsvField(results.origin[i]),
            tsvField(results.reference_translation[i]),
            tsvField(results.reference_source[i]),
            tsvField(results.paragraph[i]),
            tsvField(results.translate_paragraph[i]),
            tsvField(results.author[i]),
            tsvField(results.chapter[i]),
            tsvField(results.chapter_percent[i]),
            tsvField(results.book_percent[i]),
            tsvField(results.page[i]),
            tsvField(results.reference_kind[i]),
        }, "\t"))
    end

    -- Syncthing never syncs files named ~syncthing~*.tmp, so the partial
    -- file stays local until the rename.
    local file_dir, file_name = util.splitFilePathName(path)
    local tmp_path = (file_dir or "") .. "~syncthing~" .. file_name .. ".tmp"
    local ok, err = util.writeToFile(table.concat(lines, "\n") .. "\n", tmp_path, true, nil, true)
    if not ok then return nil, err end
    ok, err = os.rename(tmp_path, path)
    if not ok then return nil, err end
    logger.dbg("vocabanki: exported", n, "occurrences to", path)
    return n
end

return DB
