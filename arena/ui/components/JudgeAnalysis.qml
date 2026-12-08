import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: root
    objectName: "judgeAnalysisPopup"
    property var record: backend.state.record || ({})
    readonly property var evaluators: {
        const active = record && record.active_judges
        if (active && typeof active !== "string" && active.length > 0) return Array.from(active)
        if (Object.keys(((record && record.judge) || {}).scores || {}).length > 0
                || record.llm_judge_status === "error" || record.stage === "judge_error"
                || !!((record && record.judge_reasoning) || "").trim()
                || !!((record && record.judge_preview) || "").trim()) {
            return ["LLM"]
        }
        return []
    }
    readonly property bool isSingleLlm: evaluators.length <= 1 && (evaluators.length === 0 || evaluators[0] === "LLM")
    readonly property bool hasVerdict: Object.keys((record.judge || {}).scores || {}).length > 0
    readonly property bool hasContent: evaluators.some(key => hasEvaluatorVerdict(key) || statusFor(key) === "error")
        || !!(record.judge_reasoning || "").trim() || !!(record.judge_preview || "").trim()

    function evaluatorTitle(key) {
        return key === "LLM" ? "LLM Judge" : ("SystemOne · " + key)
    }

    function verdictFor(key) {
        if (key === "LLM") return record.judge || ({})
        return (record.systemone_judges || {})[key] || ({})
    }

    function hasEvaluatorVerdict(key) {
        const v = verdictFor(key)
        if (key === "LLM") return Object.keys(v.scores || {}).length > 0
        return v.status === "completed" && (
            !!v.winner
            || Object.keys(v.scores || {}).length > 0
            || Object.keys(v.mistranslation || {}).length > 0
        )
    }

    function statusFor(key) {
        if (key === "LLM") {
            if (record.llm_judge_status) return record.llm_judge_status
            if (Object.keys((record.judge || {}).scores || {}).length > 0) return "completed"
            if (record.stage === "judging") return "running"
            if (record.stage === "judge_error") return "error"
            return ""
        }
        const entry = (record.systemone_judges || {})[key]
        return entry ? (entry.status || "") : ""
    }

    function errorFor(key) {
        if (key === "LLM") return record.llm_judge_error || ""
        const entry = (record.systemone_judges || {})[key]
        return entry ? (entry.error || "") : ""
    }

    function latencyFor(key) {
        if (key === "LLM") return Number(record.judge_latency || 0)
        const entry = (record.systemone_judges || {})[key]
        return entry ? Number(entry.latency || 0) : 0
    }

    function usageTextFor(key) {
        const usage = key === "LLM" ? (record.judge_usage || ({})) : (((record.systemone_judges || {})[key] || ({})).usage || ({}))
        if (usage.total_tokens !== undefined) return usage.total_tokens + " tok"
        if (usage.input_tokens !== undefined) {
            const out = usage.output_tokens || 0
            return out > 0 ? (usage.input_tokens + "→" + out + " tok") : (usage.input_tokens + " in tok")
        }
        return ""
    }

    width: Math.min(1120, parent.width - 60)
    height: Math.min(780, parent.height - 70)
    x: (parent.width - width) / 2
    y: (parent.height - height) / 2
    padding: 26; modal: true; focus: true
    background: Rectangle { color: Theme.card; radius: 22 }
    Overlay.modal: Rectangle { color: Theme.overlay }

    contentItem: ColumnLayout {
        spacing: 18
        RowLayout {
            Text { objectName: "judgeAnalysisHeading"; text: "Judge 评审"; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.dialogTitleSize; font.weight: Theme.emphasisWeight }
            Item { Layout.fillWidth: true }
            ArenaButton { iconName: "close"; kind: "ghost"; onClicked: root.close(); Accessible.name: "关闭评审" }
        }

        PreviewPane {
            objectName: "judgeReaderReasoning"
            visible: root.isSingleLlm && !!text
            Layout.fillWidth: true; Layout.preferredHeight: Math.max(100, root.height * 0.28)
            heading: root.record.id ? "思考过程" : ""
            muted: true; textSize: Theme.controlSize
            text: root.record.judge_reasoning || ""
            streaming: root.record.stage === "judging"
        }

        Loader {
            visible: root.isSingleLlm
            Layout.fillWidth: true; Layout.fillHeight: true
            Layout.minimumHeight: root.hasVerdict ? implicitHeight : 0
            sourceComponent: root.hasVerdict ? singleResults : singleLiveOutput
        }

        ScrollView {
            id: multiCompareScroll
            objectName: "multiJudgeCompareScroll"
            visible: !root.isSingleLlm
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: availableWidth
            clip: true
            rightPadding: ScrollBar.vertical.width + 6
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

            ColumnLayout {
                width: multiCompareScroll.availableWidth
                spacing: 16

                GridLayout {
                    id: compareGrid
                    Layout.fillWidth: true
                    columns: compareGrid.width >= 820 ? Math.min(3, Math.max(1, root.evaluators.length)) : 1
                    columnSpacing: 12
                    rowSpacing: 12
                    uniformCellWidths: true
                    uniformCellHeights: true

                    Repeater {
                        model: root.evaluators
                        Rectangle {
                            id: colCard
                            required property string modelData
                            readonly property var evVerdict: root.verdictFor(modelData)
                            readonly property string evStatus: root.statusFor(modelData)
                            readonly property string evError: root.errorFor(modelData)
                            readonly property bool evHasVerdict: root.hasEvaluatorVerdict(modelData)
                            readonly property bool evSystemOne: modelData !== "LLM"
                            readonly property var evMistranslation: evVerdict.mistranslation || ({})
                            readonly property bool evMajorMistranslationScope: evVerdict.mistranslation_scope === "major"
                            readonly property var evMisKeys: ["A", "B", "C"].filter(k => evMistranslation[k] !== undefined)
                            readonly property real evLatency: root.latencyFor(modelData)
                            readonly property string evUsage: root.usageTextFor(modelData)
                            readonly property var lowConf: evVerdict.low_confidence_questions || []

                            objectName: "judgeComparisonColumn" + modelData
                            Layout.fillWidth: true; Layout.fillHeight: true
                            Layout.minimumHeight: implicitHeight
                            implicitHeight: colContent.implicitHeight + 28
                            radius: 12
                            color: Theme.background

                            ColumnLayout {
                                id: colContent
                                anchors.fill: parent; anchors.margins: 14
                                spacing: 10

                                RowLayout {
                                    Layout.fillWidth: true; spacing: 6
                                    Text {
                                        text: root.evaluatorTitle(colCard.modelData)
                                        color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.cardTitleSize; font.weight: Theme.emphasisWeight
                                        Layout.fillWidth: true; elide: Text.ElideRight
                                    }
                                    Text {
                                        visible: colCard.evLatency > 0 || !!colCard.evUsage
                                        text: [colCard.evLatency > 0 ? colCard.evLatency.toFixed(2) + "s" : "", colCard.evUsage].filter(Boolean).join(" · ")
                                        color: Theme.secondary; font.family: Theme.font; font.pixelSize: Theme.tinySize; font.weight: Theme.bodyWeight
                                    }
                                }

                                Rectangle {
                                    visible: colCard.evHasVerdict
                                    Layout.fillWidth: true
                                    implicitHeight: winnerRow.implicitHeight + 12
                                    radius: 8
                                    color: Theme.accentSoft
                                    RowLayout {
                                        id: winnerRow
                                        anchors.fill: parent; anchors.margins: 6; anchors.leftMargin: 10; anchors.rightMargin: 10; spacing: 6
                                        Icon { name: "trophy"; color: Theme.accent; implicitWidth: 15; implicitHeight: 15 }
                                        Text {
                                            text: (colCard.evVerdict.winner_basis === "mistranslation"
                                                  ? (colCard.evMajorMistranslationScope ? "严重翻译错误概率最低 · Agent " : "错译风险最低 · Agent ")
                                                  : "最高得分: Agent ")
                                                  + (colCard.evVerdict.winner || "")
                                            color: Theme.accent; font.family: Theme.font; font.pixelSize: Theme.controlSize; font.weight: Theme.emphasisWeight
                                            Layout.fillWidth: true
                                        }
                                        Text {
                                            text: {
                                                const w = colCard.evVerdict.winner
                                                if (!w) return ""
                                                if (colCard.evVerdict.winner_basis === "mistranslation") {
                                                    const mp = colCard.evMistranslation[w]
                                                    return mp !== undefined ? Math.round(Number(mp) * 100) + "%" : ""
                                                }
                                                const ws = (colCard.evVerdict.scores || {})[w]
                                                return ws !== undefined ? Number(ws).toFixed(2) : ""
                                            }
                                            color: Theme.accent; font.family: Theme.font; font.pixelSize: Theme.controlSize; font.weight: Theme.emphasisWeight
                                        }
                                    }
                                }

                                Text {
                                    visible: !colCard.evHasVerdict
                                    text: colCard.evStatus === "error" ? (colCard.evError || "评审失败")
                                        : colCard.evStatus === "cancelled" ? "评审已取消" : "正在评审…"
                                    color: colCard.evStatus === "error" ? Theme.error : Theme.secondary
                                    font.family: Theme.font; font.pixelSize: Theme.controlSize; font.weight: Theme.bodyWeight
                                    wrapMode: Text.WordWrap; verticalAlignment: Text.AlignVCenter
                                    Layout.fillWidth: true; Layout.fillHeight: true
                                }

                                ColumnLayout {
                                    objectName: "judgeComparisonMistranslation" + colCard.modelData
                                    visible: colCard.evHasVerdict && colCard.evSystemOne && colCard.evMisKeys.length > 0
                                    Layout.fillWidth: true; spacing: 4
                                    Text {
                                        objectName: "judgeComparisonMistranslationHeading" + colCard.modelData
                                        visible: !colCard.evMajorMistranslationScope
                                        text: "错译风险"
                                        color: Theme.secondary; font.family: Theme.font; font.pixelSize: Theme.tinySize; font.weight: Theme.emphasisWeight
                                        Layout.fillWidth: true
                                    }
                                    TextMetrics {
                                        id: mistranslationStatusWidth
                                        text: "错译迹象较弱（100%）"
                                        font.family: Theme.font; font.weight: Theme.bodyWeight; font.pixelSize: Theme.tinySize
                                    }
                                    Repeater {
                                        model: colCard.evMisKeys
                                        RowLayout {
                                            id: misDiagRow
                                            required property string modelData
                                            readonly property real prob: Number(colCard.evMistranslation[modelData] || 0)
                                            Layout.fillWidth: true; spacing: 8
                                            Text { text: modelData; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.tinySize; font.weight: Theme.emphasisWeight; Layout.preferredWidth: 14 }
                                            Rectangle {
                                                Layout.fillWidth: true; height: 6; radius: 3; color: Theme.line
                                                Rectangle {
                                                    width: Math.max(2, parent.width * Math.min(1, Math.max(0, misDiagRow.prob)))
                                                    height: parent.height; radius: 3
                                                    color: mistranslationStatus.color
                                                }
                                            }
                                            MistranslationStatus {
                                                id: mistranslationStatus
                                                objectName: "judgeComparisonMistranslationValue" + colCard.modelData + misDiagRow.modelData
                                                probability: misDiagRow.prob
                                                majorScope: colCard.evMajorMistranslationScope
                                                font.pixelSize: Theme.tinySize
                                                Layout.preferredWidth: majorScope ? mistranslationStatusWidth.advanceWidth : 36
                                                horizontalAlignment: Text.AlignRight
                                            }
                                        }
                                    }
                                }

                                RowLayout {
                                    visible: colCard.evHasVerdict && colCard.evSystemOne && colCard.evVerdict.terminology_probability !== undefined && colCard.evVerdict.terminology_probability !== null
                                    Layout.fillWidth: true
                                    Text {
                                        text: "术语适用: " + (colCard.evVerdict.terminology_applicable ? "适用" : "不适用")
                                              + " (" + Math.round(Number(colCard.evVerdict.terminology_probability) * 100) + "%)"
                                        color: Theme.secondary; font.family: Theme.font; font.pixelSize: Theme.tinySize
                                        Layout.fillWidth: true
                                    }
                                }

                                Text {
                                    visible: colCard.evHasVerdict && colCard.evSystemOne && colCard.lowConf.length > 0
                                    text: "注意：" + colCard.lowConf.length + " 项评分标签置信度偏低"
                                    color: Theme.secondary; font.family: Theme.font; font.pixelSize: Theme.tinySize
                                    wrapMode: Text.WordWrap; Layout.fillWidth: true
                                }

                                Repeater {
                                    model: ["A", "B", "C"]
                                    ColumnLayout {
                                        id: candCol
                                        required property string modelData
                                        readonly property var sc: (colCard.evVerdict.scores || {})[modelData]
                                        readonly property var card: (colCard.evVerdict.candidates || {})[modelData] || ({})
                                        objectName: "judgeComparisonCandidate" + colCard.modelData + modelData
                                        visible: sc !== undefined
                                        Layout.fillWidth: true; Layout.fillHeight: true
                                        Layout.verticalStretchFactor: 1
                                        spacing: 3
                                        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
                                        RowLayout {
                                            Layout.fillWidth: true; Layout.fillHeight: true
                                            Layout.verticalStretchFactor: 1
                                            Layout.topMargin: 4; spacing: 6
                                            Text { text: "Agent " + candCol.modelData; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.bodySize; font.weight: Theme.emphasisWeight }
                                            Icon { visible: colCard.evVerdict.winner === candCol.modelData; name: "trophy"; color: Theme.accent; implicitWidth: 14; implicitHeight: 14 }
                                            Item { Layout.fillWidth: true; Layout.fillHeight: true }
                                            Text { text: candCol.sc !== undefined ? Number(candCol.sc).toFixed(2) : ""; color: colCard.evVerdict.winner === candCol.modelData ? Theme.accent : Theme.text; font.family: Theme.font; font.pixelSize: Theme.bodySize; font.weight: Theme.emphasisWeight }
                                        }
                                        GridLayout {
                                            Layout.fillWidth: true; Layout.fillHeight: true
                                            // Give each of the two score rows the same share as the candidate header.
                                            Layout.verticalStretchFactor: 2
                                            columns: 2; columnSpacing: 8; rowSpacing: 2
                                            uniformCellHeights: true
                                            Repeater {
                                                model: [{key:"fidelity",name:"忠实"},{key:"fluency",name:"表达"},{key:"terminology",name:"术语"},{key:"style",name:"文体"}]
                                                RowLayout {
                                                    required property var modelData
                                                    Layout.fillWidth: true; Layout.fillHeight: true; spacing: 4
                                                    Text {
                                                        text: modelData.name
                                                        color: Theme.secondary; font.family: Theme.font; font.pixelSize: Theme.captionSize
                                                        Layout.fillWidth: true; Layout.fillHeight: true
                                                        verticalAlignment: Text.AlignVCenter
                                                    }
                                                    Text { text: modelData.key === "terminology" && candCol.card[modelData.key] == null ? "不适用" : candCol.card[modelData.key] !== undefined ? Number(candCol.card[modelData.key]).toFixed(1) : ""; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.captionSize; font.weight: Theme.emphasisWeight }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                PreviewPane {
                    objectName: "judgeMultiReaderReasoning"
                    visible: root.evaluators.indexOf("LLM") !== -1 && !!(root.record.judge_reasoning || "").trim()
                    Layout.fillWidth: true
                    Layout.preferredHeight: 180
                    heading: "LLM 思考过程"
                    muted: true; textSize: Theme.controlSize
                    text: root.record.judge_reasoning || ""
                    streaming: root.record.llm_judge_status === "running"
                }
            }
        }
    }

    Component {
        id: singleLiveOutput
        PreviewPane {
            objectName: "judgeReaderOutput"
            heading: root.record.id ? "评审输出" : ""
            textSize: Theme.readingSize
            text: root.record.judge_preview || ""
            streaming: root.record.stage === "judging"
        }
    }

    Component {
        id: singleResults
        Rectangle {
            implicitHeight: resultLayout.implicitHeight + 20
            color: Theme.background; radius: 10
            ColumnLayout {
                id: resultLayout
                anchors.fill: parent; anchors.margins: 10; spacing: 8
                Text {
                    text: "评审结果"; color: Theme.secondary
                    font.family: Theme.font; font.pixelSize: Theme.bodySize; font.weight: Theme.emphasisWeight
                }
                JudgeReview {
                    objectName: "expandedJudgeReview"
                    Layout.fillWidth: true; Layout.fillHeight: true
                    Layout.minimumHeight: resultContentHeight
                    resultHorizontalMargin: 0
                    record: root.record
                }
            }
        }
    }
}
