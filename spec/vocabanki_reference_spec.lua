describe("vocabanki paragraph translations", function()
    local DocumentRegistry, Reference, Archiver, tmp

    local CONTAINER = [[<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>]]
    local OPF = [[<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">x</dc:identifier><dc:title>Don Quijote de la Mancha</dc:title><dc:language>es</dc:language></metadata><manifest><item id="ch" href="ch.xhtml" media-type="application/xhtml+xml"/><item id="notes" href="notes.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="ch"/><itemref idref="notes"/></spine></package>]]
    local function page(body)
        return [[<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>x</title></head><body>]] .. body .. "</body></html>"
    end
    local function ref(n)
        return string.format([[<a href="notes.xhtml#n%d" id="n%d-ref" epub:type="noteref" class="bitextual-note-ref">↔</a>]], n, n)
    end
    local NOTES = page([[<aside id="n1" epub:type="footnote" class="bitextual-translation-note"><p>In a village of La Mancha, the name of which I have no desire to call to mind, there lived not long since one of those gentlemen that keep a lance in the lance-rack, an old buckler, a lean hack, and a greyhound for coursing.</p><a href="ch.xhtml#n1-ref">Back</a></aside>]]
        .. [[<aside id="n2" epub:type="footnote" class="bitextual-translation-note"><p>He had in his house a housekeeper past forty, a niece under twenty, and a lad for the field and market-place, who used to saddle the hack as well as handle the bill-hook.</p></aside>]])

    local function makeEpub(path, body, notes)
        local writer = Archiver.Writer:new{}
        assert(writer:open(path, "epub"))
        writer:addFileFromMemory("mimetype", "application/epub+zip")
        writer:setZipCompression("deflate")
        writer:addFileFromMemory("META-INF/container.xml", CONTAINER)
        writer:addFileFromMemory("OEBPS/content.opf", OPF)
        writer:addFileFromMemory("OEBPS/ch.xhtml", page(body))
        writer:addFileFromMemory("OEBPS/notes.xhtml", notes or NOTES)
        writer:close()
    end

    local function lookup(path, word)
        local doc = DocumentRegistry:openDocument(path)
        doc:loadDocument()
        doc:render()
        local hits = doc:findAllText(word, true, 0, 1, false, 0)
        local translation, source, kind = Reference.fromSelection(doc, hits[1].start, word)
        doc:close()
        return translation, source, kind
    end

    setup(function()
        require("commonrequire")
        package.path = "plugins/vocabanki.koplugin/?.lua;" .. package.path
        DocumentRegistry = require("document/documentregistry")
        Reference = require("vocabanki_reference")
        Archiver = require("ffi/archiver")
        tmp = os.tmpname()
        os.remove(tmp)
        os.execute("mkdir -p " .. tmp)
    end)

    teardown(function()
        os.execute("rm -rf " .. tmp)
    end)

    it("reads the translation of <p> paragraphs", function()
        local path = tmp .. "/paragraphs.epub"
        makeEpub(path, "<p>En un lugar de la Mancha, de cuyo nombre no quiero acordarme, no ha mucho tiempo que vivía un hidalgo de los de lanza en astillero, adarga antigua, rocín flaco y galgo corredor. " .. ref(1) .. "</p>"
            .. "<p>Tenía en su casa una ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la podadera. " .. ref(2) .. "</p>")
        assert.are.same("In a village of La Mancha, the name of which I have no desire to call to mind, there lived not long since one of those gentlemen that keep a lance in the lance-rack, an old buckler, a lean hack, and a greyhound for coursing.", lookup(path, "astillero"))
        assert.are.same("He had in his house a housekeeper past forty, a niece under twenty, and a lad for the field and market-place, who used to saddle the hack as well as handle the bill-hook.", lookup(path, "podadera"))
        local _, source = lookup(path, "podadera")
        assert.are.same("Tenía en su casa una ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la podadera.", source)
    end)

    it("reads the translation of <span> paragraphs inside one block", function()
        local path = tmp .. "/spans.epub"
        makeEpub(path, "<p><span>En un lugar de la Mancha, de cuyo nombre no quiero acordarme, no ha mucho tiempo que vivía un hidalgo de los de lanza en astillero, adarga antigua, rocín flaco y galgo corredor. " .. ref(1) .. "</span><br/><br/>"
            .. "<span>Tenía en su casa una ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la podadera. " .. ref(2) .. "</span></p>")
        assert.are.same("He had in his house a housekeeper past forty, a niece under twenty, and a lad for the field and market-place, who used to saddle the hack as well as handle the bill-hook.", lookup(path, "podadera"))
        assert.are.same("In a village of La Mancha, the name of which I have no desire to call to mind, there lived not long since one of those gentlemen that keep a lance in the lance-rack, an old buckler, a lean hack, and a greyhound for coursing.", lookup(path, "astillero"))
        local _, source = lookup(path, "astillero")
        assert.are.same("En un lugar de la Mancha, de cuyo nombre no quiero acordarme, no ha mucho tiempo que vivía un hidalgo de los de lanza en astillero, adarga antigua, rocín flaco y galgo corredor.", source)
    end)

    it("tells machine-made translations apart (bitextual-epub --translate)", function()
        local body = "<p>Tenía en su casa una ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la podadera. " .. ref(2) .. "</p>"
        local published = tmp .. "/published.epub"
        makeEpub(published, body)
        local _, _, kind = lookup(published, "podadera")
        assert.is_nil(kind)
        local machine = tmp .. "/machine.epub"
        makeEpub(machine, body, (NOTES:gsub('class="bitextual%-translation%-note"', 'class="bitextual-translation-note bitextual-machine-translation"')))
        local translation, _, machine_kind = lookup(machine, "podadera")
        assert.are.same("machine", machine_kind)
        assert.truthy(translation:find("housekeeper past forty", 1, true))
    end)

    it("reads books made by the first bitextual version (class note-ref)", function()
        local path = tmp .. "/old.epub"
        local old_ref = ref(2):gsub("bitextual%-note%-ref", "note-ref")
        makeEpub(path, "<p>Tenía en su casa una ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la podadera. " .. old_ref .. "</p>")
        assert.are.same("He had in his house a housekeeper past forty, a niece under twenty, and a lad for the field and market-place, who used to saddle the hack as well as handle the bill-hook.", lookup(path, "podadera"))
    end)

    it("returns nothing for books without translation links", function()
        local path = tmp .. "/plain.epub"
        makeEpub(path, "<p>Tenía en su casa una ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la podadera.</p>")
        assert.is_nil(lookup(path, "podadera"))
    end)

    it("reads the paragraph for machine translation", function()
        local path = tmp .. "/plain2.epub"
        makeEpub(path, "<p>Primero.</p><p>Tenía en su casa una ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la podadera. "
            .. "Frisaba la edad de nuestro hidalgo con los cincuenta años; era de complexión recia, seco de carnes, enjuto de rostro, gran madrugador y amigo de la caza.</p>")
        local doc = DocumentRegistry:openDocument(path)
        doc:loadDocument()
        doc:render()
        local hits = doc:findAllText("podadera", true, 0, 1, false, 0)
        local paragraph = Reference.paragraphText(doc, hits[1].start, "podadera")
        doc:close()
        assert.are.same("Tenía en su casa una ama que pasaba de los cuarenta, y una sobrina que no llegaba a los veinte, y un mozo de campo y plaza, que así ensillaba el rocín como tomaba la podadera. "
            .. "Frisaba la edad de nuestro hidalgo con los cincuenta años; era de complexión recia, seco de carnes, enjuto de rostro, gran madrugador y amigo de la caza.", paragraph)
    end)

    it("splits HTML at translation links", function()
        local segments = Reference.segments("<span>Uno. " .. ref(1) .. "</span><span>Dos. " .. ref(2) .. "</span>")
        assert.are.same(2, #segments)
        assert.are.same("Uno.", segments[1].text)
        assert.are.same("notes.xhtml#n2", segments[2].href)
        assert.are.same("/a/b[2]", Reference.parentXPointer("/a/b[2]/text().5"))
        assert.are.same("/a", Reference.parentXPointer("/a/b[2]"))
    end)
end)
