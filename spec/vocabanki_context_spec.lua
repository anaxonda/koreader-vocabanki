describe("vocabanki context", function()
    local Context

    setup(function()
        require("commonrequire")
        package.path = "plugins/vocabanki.koplugin/?.lua;" .. package.path
        Context = require("vocabanki_context")
    end)

    it("extracts the containing sentence", function()
        local context = Context.contextFromParts(
            "Before. The quick ",
            "brown",
            " fox jumps. After.",
            Context.MODE_SENTENCE)
        assert.are.same("The quick brown fox jumps.", context)
    end)

    it("extracts one sentence on either side", function()
        local context = Context.contextFromParts(
            "First sentence. The quick ",
            "brown",
            " fox jumps. Third sentence.",
            Context.MODE_SURROUNDING)
        assert.are.same("First sentence. The quick brown fox jumps. Third sentence.", context)
    end)

    it("extracts paragraph-like context from blank lines", function()
        local context = Context.contextFromParts(
            "Previous paragraph.\n\nThis paragraph starts ",
            "here",
            " and continues.\n\nNext paragraph.",
            Context.MODE_PARAGRAPH)
        assert.are.same("This paragraph starts here and continues.", context)
    end)

    it("supports Japanese punctuation", function()
        local context = Context.contextFromParts(
            "前の文です。これは",
            "語",
            "を含む文です。次です。",
            Context.MODE_SENTENCE)
        assert.are.same("これは語を含む文です。", context)
    end)

    it("drops decoration-only lines around the context", function()
        assert.are.same("Camina por la orilla, despacio.",
            Context.cleanupText("\226\134\148\n  Camina por la orilla, despacio.\n* * *"))
        assert.are.same("No\nOtro.", Context.cleanupText("No\nOtro."))
        assert.are.same("dijo la buena señora:", Context.cleanupText("dijo la buena señora: \226\134\148"))
    end)
    it("keeps widening until the sentence is complete on both sides", function()
        local prev_full = "Otra frase. Frisaba la edad de nuestro "
        local next_full = " con los cincuenta años; era de complexión recia, seco de carnes, enjuto de rostro, gran madrugador y amigo de la caza. Quieren decir que tenía el sobrenombre de Quijada."
        local highlight = { selected_text = { text = "hidalgo" } }
        function highlight:getSelectedWordContext(n)
            -- A small window holds the sentence start but not its end.
            local keep = math.min(#next_full, n * 2)
            return prev_full, next_full:sub(1, keep)
        end
        local context = Context.extract({ highlight = highlight }, "hidalgo", Context.MODE_SENTENCE)
        assert.are.same("Frisaba la edad de nuestro hidalgo con los cincuenta años; era de complexión recia, "
            .. "seco de carnes, enjuto de rostro, gran madrugador y amigo de la caza.", context)
    end)
    it("ends a sentence at a paragraph break", function()
        local context = Context.contextFromParts("Así fue. Al ",
            "ceñirle", " la espada, dijo la buena señora:\n—Dios haga a vuestra merced muy venturoso caballero y le dé ventura en lides.",
            Context.MODE_SENTENCE)
        assert.are.same("Al ceñirle la espada, dijo la buena señora:", context)
    end)
    it("keeps dialogue narration in the sentence", function()
        local context = Context.contextFromParts("Primero. —¡Ta, ta! —dijo el ", "cura",
            "—. Luego.", Context.MODE_SENTENCE)
        assert.are.same("—¡Ta, ta! —dijo el cura—.", context)
    end)
end)
