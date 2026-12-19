describe("vocabanki plugin", function()
    local VocabAnki, DB, UIManager, tmp

    setup(function()
        require("commonrequire")
        UIManager = require("ui/uimanager")
        package.path = "plugins/vocabanki.koplugin/?.lua;" .. package.path
        DB = require("vocabanki_db")
        tmp = os.tmpname()
        os.remove(tmp)
        os.execute("mkdir -p " .. tmp)
        DB.path = tmp .. "/vocabanki.sqlite3"
        DB.vocabbuilder_path = tmp .. "/missing.sqlite3"
        G_reader_settings:saveSetting("vocabanki", {
            enabled = true,
            setup_done = true,
            export_path = tmp .. "/out/vocabulary_anki.tsv",
        })
        VocabAnki = dofile("plugins/vocabanki.koplugin/main.lua")
    end)

    teardown(function()
        G_reader_settings:delSetting("vocabanki")
        os.execute("rm -rf " .. tmp)
    end)

    it("records a lookup, exports it, and lets the event through", function()
        local menu_owner
        local plugin = VocabAnki:new{
            ui = { menu = { registerToMainMenu = function(_, owner) menu_owner = owner end } },
        }
        assert.are.equal(plugin, menu_owner)

        local menu_items = {}
        plugin:addToMainMenu(menu_items)
        assert.truthy(menu_items.vocabanki.sub_item_table)

        assert.is_nil(plugin:onWordLookedUp("ronquido", "Don Quijote de la Mancha"))
        assert.truthy(plugin.export_pending)
        plugin:onSuspend()
        assert.falsy(plugin.export_pending)

        local file = assert(io.open(tmp .. "/out/vocabulary_anki.tsv"))
        local data = file:read("*all")
        file:close()
        assert.truthy(data:find("\tronquido\t", 1, true))
        assert.truthy(data:find("Don Quijote de la Mancha", 1, true))

        plugin:writeHeartbeat()
        assert.truthy(io.open(tmp .. "/out/vocabanki_heartbeat.txt"))
        assert.truthy(plugin:statusText():find("Recorded lookups: 1", 1, true))
        UIManager:unschedule(plugin.export_task)
    end)

    it("works out author, chapter and position in the book", function()
        local ui = {
            doc_props = { authors = "Miguel de Cervantes\nOtro" },
            document = {
                getPageFromXPointer = function() return 50 end,
                getPageCount = function() return 200 end,
            },
            pagemap = {
                has_pagemap_document_provided = true,
                getXPointerPageLabel = function() return "154" end,
            },
            toc = {
                getTocTitleByPage = function() return "XII" end,
                getChapterPagesDone = function() return 5 end,
                getChapterPageCount = function() return 20 end,
            },
        }
        local location = VocabAnki.bookLocation(ui, "/body/DocFragment[3]/body/p[2]/text().4")
        assert.are.same({ author = "Miguel de Cervantes, Otro", book_percent = 25, chapter = "XII",
            chapter_percent = 25, page = "154" }, location)
        ui.toc.getChapterPageCount = function() return 150 end
        assert.is_nil(VocabAnki.bookLocation(ui, "/body/DocFragment[3]/body/p[2]/text().4").chapter)
        -- Nothing known: nothing invented.
        assert.are.same({}, VocabAnki.bookLocation({}, nil))
    end)
end)
