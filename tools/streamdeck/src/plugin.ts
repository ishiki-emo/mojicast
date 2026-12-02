import streamDeck from "@elgato/streamdeck";

import {
	BoxAction,
	ClearAction,
	CounterAction,
	EngineAction,
	FxAction,
	PresetAction,
	RandomAction,
	SceneAction,
	VrchatAction,
	VrchatSourceAction,
	WordFxAction,
	WordSetAction,
} from "./actions";
import { loadGlobalSettings } from "./mojicast";

streamDeck.logger.setLevel("info");

for (const a of [
	new EngineAction(),
	new ClearAction(),
	new SceneAction(),
	new PresetAction(),
	new BoxAction(),
	new WordSetAction(),
	new RandomAction(),
	new FxAction(),
	new CounterAction(),
	new WordFxAction(),
	new VrchatAction(),
	new VrchatSourceAction(),
]) {
	streamDeck.actions.registerAction(a);
}

await streamDeck.connect();
await loadGlobalSettings();
