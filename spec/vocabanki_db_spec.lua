describe("vocabanki database", function()
    local Context, DB, tmp

    setup(function()
        require("commonrequire")
        package.path = "plugins/vocabanki.koplugin/?.lua;" .. package.path
        Context = require("vocabanki_context")
        DB = require("vocabanki_db")
        tmp = os.tmpname()
        os.remove(tmp)
        os.execute("mkdir -p " .. tmp)
        DB.path = tmp .. "/vocabanki.sqlite3"
        DB.vocabbuilder_path = tmp .. "/vocabulary_builder.sqlite3"
    end)

    teardown(function()
        os.execute("rm -rf " .. tmp)
    end)

    local function readFile(path)
        local file = assert(io.open(path, "r"))
        local data = file:read("*all")
        file:close()
        return data
    end

    it("exports occurrences with plain integer timestamps", function()
        DB:insertOccurrence{
            word = "smoke", book_title = "Smoke Book", time = 1786508152,
            context = "A smoke\ttest.\nSecond line.", context_mode = "sentence",
        }
        local path = tmp .. "/out/vocabulary_anki.tsv"
        assert.are.same(1, DB:exportTSV(path))
        local data = readFile(path)
        assert.truthy(data:match("^occurrence_id\tword"))
        assert.truthy(data:find("A smoke test.<br>Second line.", 1, true))
        assert.truthy(data:find("\t1786508152\t1786508152\t", 1, true))
        assert.falsy(data:find("LL", 1, true))
    end)

    it("backfills and follows vocabulary builder deletes", function()
        local SQ3 = require("lua-ljsqlite3/init")
        local vb = SQ3.open(DB.vocabbuilder_path)
        vb:exec([[
            CREATE TABLE title (id INTEGER PRIMARY KEY, name TEXT UNIQUE);
            CREATE TABLE vocabulary (word TEXT PRIMARY KEY, title_id INTEGER, create_time INTEGER,
                prev_context TEXT, next_context TEXT, highlight TEXT);
            INSERT INTO title VALUES (1, 'Don Quijote de la Mancha');
            INSERT INTO vocabulary VALUES ('ronquido', 1, 10, 'Antes. El perro duerme con un suave ', ' de vez en cuando. Luego.', NULL);
            INSERT INTO vocabulary VALUES ('demorando', 1, 20, 'Camina, ', ' la vuelta. Más.', NULL);
            INSERT INTO vocabulary VALUES ('antiguo', 1, 5, 'Una palabra ', ' de antes.', NULL);
            INSERT INTO vocabulary VALUES ('sincontexto', 1, 30, NULL, NULL, NULL);
        ]])
        vb:close()

        -- "antiguo" predates the cutoff and "sincontexto" has no context.
        assert.are.same(2, DB:backfillFromVocabBuilder(Context, Context.MODE_SENTENCE, 10, true))
        assert.are.same(2, DB:backfillFromVocabBuilder(Context, Context.MODE_SENTENCE, 10))
        assert.are.same(0, DB:backfillFromVocabBuilder(Context, Context.MODE_SENTENCE, 10))

        local path = tmp .. "/vocabulary_anki.tsv"
        assert.are.same(3, DB:exportTSV(path, true))
        assert.truthy(readFile(path):find("El perro duerme con un suave ronquido de vez en cuando.", 1, true))

        vb = SQ3.open(DB.vocabbuilder_path)
        vb:exec("DELETE FROM vocabulary WHERE word = 'ronquido';")
        vb:close()
        assert.are.same(2, DB:exportTSV(path, true)) -- "smoke" does not follow the vocabulary builder
        assert.are.same(3, DB:exportTSV(path, false))
    end)
end)
