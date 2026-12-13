import QtQuick
import QtQuick.Controls
import QtQuick.Window
import QtQuick.Layouts
import '..'
import '../Backend.js' as Backend
Rectangle {
    id: card
    property var persona: null
    property string expressionRef: ''
    property bool collapsed: false
    property bool connected: false
    implicitHeight: content.implicitHeight + Theme.gap * 2
    radius: Theme.radius
    color: Theme.surface
    ColumnLayout {
        id: content
        anchors.fill: parent
        anchors.margins: Theme.gap
        spacing: Theme.gap
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: card.collapsed ? 0 : Math.min(width * 0.48, Window.window ? Window.window.height * 0.24 : width * 0.48)
            visible: height > 0
            clip: true
            radius: Theme.radius
            gradient: Gradient { GradientStop { position: 0; color: Theme.raised } GradientStop { position: 1; color: Theme.background } }
            Behavior on Layout.preferredHeight { NumberAnimation { duration: Theme.duration } }
            Image {
                id: portrait
                anchors.fill: parent
                source: Backend.imageUrl(card.expressionRef || Backend.avatar(card.persona))
                fillMode: Image.PreserveAspectFit
                asynchronous: true
                opacity: status === Image.Ready ? 1 : 0
                Behavior on opacity { NumberAnimation { duration: Theme.duration } }
            }
            Label { anchors.centerIn: parent; visible: portrait.status !== Image.Ready; text: '✦'; color: Theme.accent; font.pointSize: Theme.metrics.font.pointSize * 3 }
        }
        RowLayout {
            Layout.fillWidth: true
            ColumnLayout {
                Layout.fillWidth: true
                Label { Layout.fillWidth: true; text: card.persona ? card.persona.name : 'Assistant'; color: Theme.text; font.bold: true; elide: Text.ElideRight }
                Label { Layout.fillWidth: true; text: card.persona ? card.persona.description || 'Local companion' : 'Choose a persona'; color: Theme.muted; elide: Text.ElideRight }
            }
            Label { text: card.connected ? '● Online' : '○ Offline'; color: card.connected ? Theme.success : Theme.muted }
            IconButton { glyph: card.collapsed ? 'chevron-down' : 'chevron-up'; onClicked: card.collapsed = !card.collapsed }
        }
    }
}
