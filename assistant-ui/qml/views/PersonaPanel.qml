import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs
import '..'
import '../components'
ColumnLayout {
    id: page
    required property var host
    property string editingId: ''
    property var expressions: ({})
    function edit(p) { editingId = p.id || ''; nameField.text = p.name || ''; description.text = p.description || ''; personality.text = p.personality || ''; prompt.text = p.system_prompt || ''; defaultExpression.text = p.default_expression || 'neutral'; expressions = Object.assign({}, p.expressions || {}) }
    RowLayout {
        ComboBox { id: picker; Layout.fillWidth: true; model: page.host.personas; textRole: 'name'; onActivated: page.edit(page.host.personas[currentIndex]) }
        IconButton { glyph: 'plus'; text: 'New'; onClicked: page.edit({}) }
    }
    ScrollView {
        Layout.fillWidth: true; Layout.fillHeight: true; contentWidth: availableWidth; clip: true
        ColumnLayout {
            width: parent.width; spacing: Theme.gap
            Label { text: 'IDENTITY'; color: Theme.accent; font.bold: true }
            TextField { id: nameField; Layout.fillWidth: true; placeholderText: 'Name' }
            TextArea { id: description; Layout.fillWidth: true; placeholderText: 'Description'; wrapMode: TextEdit.Wrap }
            Label { text: 'PERSONALITY'; color: Theme.accent; font.bold: true }
            TextArea { id: personality; Layout.fillWidth: true; placeholderText: 'Character traits'; wrapMode: TextEdit.Wrap }
            TextArea { id: prompt; Layout.fillWidth: true; placeholderText: 'System prompt'; wrapMode: TextEdit.Wrap }
            Label { text: 'EXPRESSIONS'; color: Theme.accent; font.bold: true }
            TextField { id: defaultExpression; Layout.fillWidth: true; placeholderText: 'Default expression'; text: 'neutral' }
            Repeater {
                model: Object.keys(page.expressions)
                delegate: RowLayout { required property string modelData; Layout.fillWidth: true
                    Label { Layout.fillWidth: true; text: modelData + ' · ' + page.expressions[modelData]; elide: Text.ElideMiddle; color: Theme.text }
                    IconButton { glyph: 'trash-2'; onClicked: { let next = Object.assign({}, page.expressions); delete next[modelData]; page.expressions = next } }
                }
            }
            RowLayout {
                TextField { id: expressionName; Layout.fillWidth: true; placeholderText: 'Expression name' }
                IconButton { text: 'Image'; glyph: 'image'; enabled: expressionName.text.trim().length > 0; onClicked: files.open() }
            }
            IconButton { Layout.fillWidth: true; text: 'Save persona'; primary: true; enabled: nameField.text.trim().length > 0; onClicked: { if (!page.editingId) page.editingId = 'persona-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2); page.host.api.savePersona(JSON.stringify({id:page.editingId,name:nameField.text,description:description.text,personality:personality.text,system_prompt:prompt.text,default_expression:defaultExpression.text,expressions:page.expressions})) } }
            IconButton { text: 'Delete persona'; glyph: 'trash-2'; enabled: !!page.editingId; onClicked: confirm.open() }
        }
    }
    FileDialog { id: files; nameFilters: ['Images (*.png *.jpg *.jpeg *.webp *.svg)']; onAccepted: { let next = Object.assign({}, page.expressions); next[expressionName.text.trim()] = decodeURIComponent(String(selectedFile).replace(/^file:\/\//,'')); page.expressions = next; expressionName.clear() } }
    Dialog { id: confirm; title: 'Delete persona?'; standardButtons: Dialog.Ok | Dialog.Cancel; anchors.centerIn: Overlay.overlay; onAccepted: { page.host.api.deletePersona(page.editingId); page.edit({}) } }
}
