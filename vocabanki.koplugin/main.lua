--[[--
Records dictionary lookups with their context and exports them for Anki.

This plugin only listens to the WordLookedUp event and keeps its own database,
so it survives KOReader updates and does not depend on the vocabulary builder.
The plugin loader sorts plugins by path, so "vocabanki" sees the event before
"vocabbuilder", whose handler consumes it.

@module koplugin.vocabanki
]]

local Context = require("vocabanki_context")
local DB = require("vocabanki_db")
local Reference = require("vocabanki_reference")
local DataStorage = require("datastorage")
local InfoMessage = require("ui/widget/infomessage")
local InputDialog = require("ui/widget/inputdialog")
local UIManager = require("ui/uimanager")
local WidgetContainer = require("ui/widget/container/widgetcontainer")
local logger = require("logger")
local util = require("util")
local _ = require("gettext")
local T = require("ffi/util").template

local SETTINGS_KEY = "vocabanki"
local EXPORT_DELAY = 3 -- seconds: batches quick successive lookups into one write
local HEARTBEAT_NAME = "vocabanki_heartbeat.txt"

-- A "vocabanki" folder in the home folder (where the books are, and what
-- people usually sync), else in KOReader's data folder.
local function defaultExportPath()
    local home = G_reader_settings:readSetting("home_dir")
    if not (home and util.directoryExists(home)) then
        home = DataStorage:getFullDataDir()
    end
    return home .. "/vocabanki/vocabulary_anki.tsv"
end

-- Early versions exported to this path when it existed, before the
-- location was a setting; such installs keep it.
local LEGACY_EXPORT_PATH = "/mnt/onboard/syncthing/koreader-vocab/vocabulary_anki.tsv"

local function loadSettings()
    local settings = G_reader_settings:readSetting(SETTINGS_KEY)
    if not settings then
        settings = {
            enabled = true,
            context_mode = Context.MODE_SENTENCE,
            follow_vocabbuilder_deletes = true,
            translate_paragraphs = true,
        }
        G_reader_settings:saveSetting(SETTINGS_KEY, settings)
    end
    if settings.setup_done and not settings.export_path and util.fileExists(LEGACY_EXPORT_PATH) then
        settings.export_path = LEGACY_EXPORT_PATH
        G_reader_settings:saveSetting(SETTINGS_KEY, settings)
    end
    settings.context_mode = settings.context_mode or Context.MODE_SENTENCE
    if settings.translate_paragraphs == nil then settings.translate_paragraphs = true end
    return settings
end

local VocabAnki = WidgetContainer:extend{
    name = "vocabanki",
    is_doc_only = false,
}

function VocabAnki:init()
    self.settings = loadSettings()
    self.ui.menu:registerToMainMenu(self)
    self.export_task = function() self:exportNow() end
    if not self.settings.setup_done then
        UIManager:nextTick(function() self:firstRunSetup() end)
    end
    UIManager:nextTick(function() self:writeHeartbeat() end)
end

--[[--
Writes a small file next to the export, at most once a day. The desktop
importer warns when it gets old, which is how a plugin removed or broken by an
update gets noticed.
]]
function VocabAnki:writeHeartbeat()
    local today = os.date("%Y-%m-%d")
    if self.settings.last_heartbeat == today then return end
    local dir = util.splitFilePathName(self:exportPath())
    if not dir or dir == "" or not util.makePath(dir) then return end
    local ok = util.writeToFile(string.format("%d\t%s\t%d\n", os.time(), today, DB:count()),
        dir .. HEARTBEAT_NAME, true)
    if ok then
        self.settings.last_heartbeat = today
        self:saveSettings()
    end
end

function VocabAnki:saveSettings()
    G_reader_settings:saveSetting(SETTINGS_KEY, self.settings)
end

function VocabAnki:exportPath()
    local path = self.settings.export_path
    if type(path) == "string" and path ~= "" then return path end
    return defaultExportPath()
end

local function vocabbuilderEnabled()
    local vb = G_reader_settings:readSetting("vocabulary_builder")
    return vb and vb.enabled or false
end

-- On a new install, only lookups from now on are recorded; earlier
-- vocabulary builder words can be added from the menu.
function VocabAnki:firstRunSetup()
    self.settings.backfill_since = self.settings.backfill_since or os.time()
    self.settings.setup_done = true
    self:saveSettings()
end

function VocabAnki:exportNow()
    UIManager:unschedule(self.export_task)
    self.export_pending = false
    local ok, count, err = pcall(DB.exportTSV, DB, self:exportPath(), self.settings.follow_vocabbuilder_deletes)
    if ok and count then
        self.settings.last_export_time = os.time()
        self.settings.last_export_count = count
        self.settings.last_export_error = nil
    else
        local message = tostring(ok and err or count)
        logger.warn("vocabanki: export failed:", message)
        self.settings.last_export_error = message
    end
    self:saveSettings()
    return ok and count
end

function VocabAnki:scheduleExport()
    self.export_pending = true
    UIManager:unschedule(self.export_task)
    UIManager:scheduleIn(EXPORT_DELAY, self.export_task)
end

local function sourceLocation(ui)
    local selected = ui and ui.highlight and ui.highlight.selected_text
    if selected and selected.pos0 then
        if type(selected.pos0) == "string" then
            return selected.pos1 and (selected.pos0 .. " - " .. tostring(selected.pos1)) or selected.pos0
        elseif type(selected.pos0) == "table" and selected.pos0.page then
            return "page:" .. tostring(selected.pos0.page)
        end
        return tostring(selected.pos0)
    end
    if ui and ui.getCurrentPage then
        local ok, page = pcall(ui.getCurrentPage, ui)
        if ok and page then
            return "page:" .. tostring(page)
        end
    end
end

--[[--
Where the lookup is in the book: author, chapter title, how far into the
chapter and into the book (percent). Each part is nil when unknown.
]]
local function bookLocation(ui, pos0)
    local location = {}
    local props = ui.doc_props or {}
    if type(props.authors) == "string" and props.authors ~= "" then
        location.author = props.authors:gsub("\n", ", ")
    end
    local document = ui.document
    if not document then return location end
    local page
    if type(pos0) == "string" and document.getPageFromXPointer then
        page = document:getPageFromXPointer(pos0)
    elseif type(pos0) == "table" and pos0.page then
        page = pos0.page
    elseif ui.getCurrentPage then
        page = ui:getCurrentPage()
    end
    -- Page number of the printed edition, when the book provides a page list.
    local pagemap = ui.pagemap
    if type(pos0) == "string" and pagemap and pagemap.has_pagemap_document_provided
            and pagemap.getXPointerPageLabel then
        local label = pagemap:getXPointerPageLabel(pos0, true)
        if label and label ~= "" then location.page = label end
    end
    local total = document.getPageCount and document:getPageCount()
    if not page or not total or total < 1 then return location end
    location.book_percent = math.floor(100 * page / total + 0.5)
    local toc = ui.toc
    if toc and toc.getTocTitleByPage then
        local chapter = toc:getTocTitleByPage(page)
        local count = toc:getChapterPageCount(page)
        -- One entry holding most of the book ("Début du texte") is not a
        -- chapter worth naming.
        if chapter and chapter ~= "" and not (count and count > total / 2) then
            location.chapter = chapter
            local done = toc:getChapterPagesDone(page)
            if done and count and count > 0 then
                location.chapter_percent = math.floor(100 * done / count + 0.5)
            end
        end
    end
    return location
end
VocabAnki.bookLocation = bookLocation

-- Event sent by ReaderDictionary. Never returns true, so other plugins
-- (the vocabulary builder) still receive it.
function VocabAnki:onWordLookedUp(word, title)
    if not self.settings.enabled or not word or word == "" then return end
    local ok, err = pcall(function()
        local context, method, prev_context, next_context, selected_text
        local reference, reference_source, reference_kind, paragraph
        local location = {}
        local selected_pos = self.ui.highlight and self.ui.highlight.selected_text
            and self.ui.highlight.selected_text.pos0
        local ok_loc, found = pcall(bookLocation, self.ui, selected_pos)
        if ok_loc then location = found end
        if self.ui.highlight then
            context, method, prev_context, next_context, selected_text =
                Context.extract(self.ui, word, self.settings.context_mode)
            local selected = self.ui.highlight.selected_text
            local ok_ref, result, source, kind = pcall(Reference.fromSelection, self.ui.document,
                selected and selected.pos0, selected_text or word)
            if ok_ref then
                reference, reference_source, reference_kind = result, source, kind
            else
                logger.warn("vocabanki: reading the paragraph translation failed:", result)
            end
            if not reference and self.settings.translate_paragraphs then
                local ok_par, text = pcall(Reference.paragraphText, self.ui.document,
                    selected and selected.pos0, selected_text or word)
                if ok_par then paragraph = text end
            end
        end
        DB:insertOccurrence{
            word = word,
            book_title = title,
            time = os.time(),
            context = context,
            context_mode = self.settings.context_mode,
            context_method = method,
            highlight = selected_text ~= word and selected_text or nil,
            prev_context = prev_context,
            next_context = next_context,
            source_path = self.ui.document and self.ui.document.file,
            source_location = sourceLocation(self.ui),
            follows_vocabbuilder = vocabbuilderEnabled(),
            reference_translation = reference,
            reference_source = reference_source,
            reference_kind = reference_kind,
            paragraph = paragraph,
            translate_paragraph = paragraph ~= nil,
            author = location.author,
            chapter = location.chapter,
            chapter_percent = location.chapter_percent,
            book_percent = location.book_percent,
            page = location.page,
        }
    end)
    if not ok then
        logger.warn("vocabanki: recording lookup failed:", err)
        return
    end
    self:scheduleExport()
end

-- Write a pending export before the device sleeps, so Syncthing has it on wake.
function VocabAnki:onSuspend()
    if self.export_pending then self:exportNow() end
end
VocabAnki.onCloseDocument = VocabAnki.onSuspend
VocabAnki.onExit = VocabAnki.onSuspend

function VocabAnki:statusText()
    local lines = {
        T(_("Words recorded: %1"), DB:count()),
        T(_("Export file: %1"), self:exportPath()),
    }
    if self.settings.last_export_time then
        table.insert(lines, T(_("Last export: %1 (%2 words)"),
            os.date("%Y-%m-%d %H:%M", self.settings.last_export_time), self.settings.last_export_count or 0))
    else
        table.insert(lines, _("Last export: never"))
    end
    if self.settings.last_export_error then
        table.insert(lines, T(_("Last error: %1"), self.settings.last_export_error))
    end
    return table.concat(lines, "\n")
end

function VocabAnki:addToMainMenu(menu_items)
    menu_items.vocabanki = {
        text = _("Vocabulary to Anki"),
        sorting_hint = "more_tools",
        sub_item_table = {
            {
                text = _("Record looked-up words"),
                help_text = _([[Every word you look up in the dictionary is saved with its sentence and its place in the book, and written to the export file for the vocabanki importer on your computer.]]),
                checked_func = function() return self.settings.enabled end,
                callback = function()
                    self.settings.enabled = not self.settings.enabled
                    self:saveSettings()
                end,
            },
            {
                text_func = function()
                    return T(_("Text saved with each word: %1"), Context.modeLabel(self.settings.context_mode, _))
                end,
                help_text = _([[Tap to switch between the sentence, the sentence with the ones before and after it, and the whole paragraph. This text becomes the front of the card.]]),
                keep_menu_open = true,
                callback = function(touchmenu_instance)
                    self.settings.context_mode = Context.nextMode(self.settings.context_mode)
                    self:saveSettings()
                    touchmenu_instance:updateItems()
                end,
            },
            {
                text = _("Translate paragraph when the book has no published translation"),
                help_text = _([[The paragraph around a lookup is sent along, and the card shows it with a machine translation. Bilingual books always use their published translation instead.]]),
                checked_func = function() return self.settings.translate_paragraphs end,
                callback = function()
                    self.settings.translate_paragraphs = not self.settings.translate_paragraphs
                    self:saveSettings()
                end,
            },
            {
                text = _("Remove words I delete in Vocabulary builder"),
                help_text = _([[When you delete a word in KOReader's Vocabulary builder, it is also removed from the export, and the importer suspends its Anki card.]]),
                checked_func = function() return self.settings.follow_vocabbuilder_deletes end,
                callback = function()
                    self.settings.follow_vocabbuilder_deletes = not self.settings.follow_vocabbuilder_deletes
                    self:saveSettings()
                    self:exportNow()
                end,
            },
            {
                text = _("Export file location"),
                help_text = _([[The file the importer on your computer reads. Your sync tool has to copy it there.]]),
                keep_menu_open = true,
                callback = function()
                    local dialog
                    dialog = InputDialog:new{
                        title = _("Export file location"),
                        input = self:exportPath(),
                        description = _("Where the file for the importer is written. Put it in a folder your sync tool (Syncthing, a cloud folder) copies to your computer, and set the importer's input to the copy there. Leave empty for the default."),
                        buttons = {{
                            { text = _("Cancel"), id = "close", callback = function() UIManager:close(dialog) end },
                            { text = _("Choose folder…"), callback = function()
                                local current = dialog:getInputText()
                                local folder, name = util.splitFilePathName(current ~= "" and current or self:exportPath())
                                if not util.directoryExists(folder) then folder = "/mnt/onboard" end
                                if not util.directoryExists(folder) then folder = DataStorage:getDataDir() end
                                local PathChooser = require("ui/widget/pathchooser")
                                UIManager:show(PathChooser:new{
                                    select_directory = true,
                                    select_file = false,
                                    show_files = false,
                                    path = folder,
                                    onConfirm = function(new_folder)
                                        new_folder = new_folder:gsub("/$", "")
                                        dialog:setInputText(new_folder .. "/" .. (name ~= "" and name or "vocabulary_anki.tsv"))
                                    end,
                                })
                            end },
                            { text = _("Save"), is_enter_default = true, callback = function()
                                self.settings.export_path = dialog:getInputText()
                                self:saveSettings()
                                UIManager:close(dialog)
                                self:exportNow()
                            end },
                        }},
                    }
                    UIManager:show(dialog)
                    dialog:onShowKeyboard()
                end,
            },
            {
                text = _("Add earlier words from vocabulary builder"),
                keep_menu_open = true,
                help_text = _([[Adds words saved in the vocabulary builder that were never recorded here, with the context the vocabulary builder kept. Each becomes an Anki card, which may cost money if the importer uses a paid language model.]]),
                callback = function()
                    local mode = self.settings.context_mode
                    local ok, available = pcall(DB.backfillFromVocabBuilder, DB, Context, mode, 0, true)
                    if not ok then
                        UIManager:show(InfoMessage:new{ text = T(_("Failed: %1"), tostring(available)) })
                        return
                    end
                    if available == 0 then
                        UIManager:show(InfoMessage:new{ text = _("No earlier words to add.") })
                        return
                    end
                    local ConfirmBox = require("ui/widget/confirmbox")
                    UIManager:show(ConfirmBox:new{
                        text = T(_("Add %1 words from the vocabulary builder?"), available),
                        ok_text = _("Add"),
                        ok_callback = function()
                            local done, count = pcall(DB.backfillFromVocabBuilder, DB, Context, mode, 0)
                            if done and count > 0 then self:exportNow() end
                            UIManager:show(InfoMessage:new{
                                text = done and T(_("Added %1 words."), count) or T(_("Failed: %1"), tostring(count)),
                            })
                        end,
                    })
                end,
            },
            {
                text = _("Write export file now"),
                keep_menu_open = true,
                callback = function()
                    self:exportNow()
                    UIManager:show(InfoMessage:new{ text = self:statusText() })
                end,
            },
            {
                text = _("Status"),
                help_text = _([[How many words are recorded, where the export file is, and when it was last written.]]),
                keep_menu_open = true,
                callback = function()
                    UIManager:show(InfoMessage:new{ text = self:statusText() })
                end,
            },
        },
    }
end

return VocabAnki
