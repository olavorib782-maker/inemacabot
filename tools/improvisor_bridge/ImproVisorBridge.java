import imp.ImproVisor;
import imp.com.ExportToMusicXMLCommand;
import imp.data.Leadsheet;
import imp.data.ChordPart;
import imp.data.MelodyPart;
import imp.data.Score;
import imp.data.Transposition;
import imp.data.advice.Advisor;
import imp.guidetone.GuideLineGenerator;
import imp.util.Preferences;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import polya.Polylist;
import polya.Tokenizer;

/** Headless command-line bridge from an Impro-Visor leadsheet to MusicXML. */
public final class ImproVisorBridge {
    private static final int EXIT_FAILURE = 1;
    private static final int EXIT_USAGE = 2;
    private static final String GUIDE_TONES_OPERATION = "guidetones";

    private ImproVisorBridge() {
    }

    public static void main(String[] args) {
        boolean improvisation = args.length == 3
                && ("improvisation".equals(args[0])
                    || "improvisation-tenor".equals(args[0])
                    || "improvisation-alto".equals(args[0]));

        boolean dual = args.length == 3
                && ("guidetones-dual".equals(args[0])
                    || "guidetones-dual-tenor".equals(args[0])
                    || "guidetones-dual-alto".equals(args[0]));

        boolean tenor = args.length == 3
                && ("guidetones-tenor".equals(args[0])
                    || "guidetones-dual-tenor".equals(args[0])
                    || "improvisation-tenor".equals(args[0]));

        boolean alto = args.length == 3
                && ("guidetones-alto".equals(args[0])
                    || "guidetones-dual-alto".equals(args[0])
                    || "improvisation-alto".equals(args[0]));

        boolean generateGuideTones = !improvisation && args.length == 3
                && (GUIDE_TONES_OPERATION.equals(args[0])
                    || tenor || alto || dual);

        boolean convertLeadsheet = args.length == 2;

        if (!generateGuideTones && !convertLeadsheet && !improvisation) {
            fail(EXIT_USAGE,
                    "Uso: ImproVisorBridge <input.ls> <output.xml>"
                    + " | ImproVisorBridge guidetones <input.ls> <output.xml>");
        }

        if (!Boolean.parseBoolean(System.getProperty("java.awt.headless"))) {
            fail(EXIT_USAGE, "Execute com -Djava.awt.headless=true.");
        }

        int pathArgumentOffset = (generateGuideTones || improvisation) ? 1 : 0;
        File input = new File(args[pathArgumentOffset]);
        File output = new File(args[pathArgumentOffset + 1]);

        if (!input.isFile() || !input.canRead()) {
            fail(EXIT_FAILURE, "Arquivo .ls inexistente ou ilegivel.");
        }

        try {
            Preferences.loadPreferences();
            loadVocabulary();

            File chordDictionary = new File(
                    ImproVisor.getVocabDirectory(),
                    "chord_musicxml.xml");

            if (!chordDictionary.isFile()) {
                throw new IllegalStateException(
                        "Dicionario MusicXML ausente: "
                        + chordDictionary);
            }

            imp.data.musicXML.ChordDescription.load(
                    chordDictionary.getAbsolutePath());

            if (imp.data.musicXML.ChordDescription.descriptions.isEmpty()) {
                throw new IllegalStateException(
                        "Dicionario MusicXML vazio.");
            }
            Advisor.readStyles();
            Score score = new Score();
            boolean parsed;

            try (InputStream stream = new FileInputStream(input)) {
                parsed = Leadsheet.readLeadSheet(new Tokenizer(stream), score);
            }

            if (!parsed) {
                fail(EXIT_FAILURE, "Falha ao interpretar o arquivo .ls.");
            }

            if (improvisation) {
                imp.lickgen.Grammar grammar = new imp.lickgen.Grammar(
                    new File(
                        System.getProperty("user.dir"),
                        "grammars/chord+approach.grammar"
                    ).getAbsolutePath());

                int slots = score.getChordProg().size();

                Polylist abstractMelody =
                    grammar.run(0, slots, null, false, true, slots);

                MelodyPart rhythm =
                    imp.data.MelodyGenerator.polylistToMelodyPart(
                        abstractMelody);

                imp.data.IntervalLearner learner =
                    new imp.data.IntervalLearner();

                MelodyPart training = new MelodyPart();

                int[] pitches = {
                    62, 65, 69, 72, 71, 69, 67, 65,
                    64, 67, 71, 72, 74, 72, 71, 67,
                    65, 64, 62, 65, 67, 69, 71, 72
                };

                for (int pitch : pitches) {
                    training.addNote(new imp.data.Note(pitch, 60));
                }

                learner.learnFrom(training);

                imp.data.MelodyGenerator generator =
                    new imp.data.MelodyGenerator(
                        learner,
                        rhythm,
                        score.getChordProg(),
                        tenor ? new int[] {44, 76} : new int[] {60, 79},
                        false,
                        true,
                        new boolean[] {true, true, true}
                    );

                MelodyPart solo = generator.melody();

                // Respeita a tessitura convencional do sax tenor.
                // Limites em som real, antes da transposicao.
                if (tenor) {
                    for (int slot = 0; slot < solo.size(); slot++) {
                        imp.data.Note note = solo.getNote(slot);

                        if (note == null || note.isRest()) {
                            continue;
                        }

                        int pitch = note.getPitch();

                        while (pitch < 44) {
                            pitch += 12;
                        }

                        while (pitch > 76) {
                            pitch -= 12;
                        }

                        if (pitch != note.getPitch()) {
                            note.setPitch(pitch);
                        }
                    }
                }

                if (solo.size() != slots) {
                    throw new IllegalStateException(
                        "Duracao incorreta da improvisacao.");
                }

                score.getPartList().set(0, solo);

                System.out.println("GRAMATICA: " + abstractMelody);
                System.out.println("DURACAO: " + solo.size());
                System.out.println("IMPROVISACAO GERADA");
            } else if (generateGuideTones) {
                replaceMelodyWithGuideTones(score);

                if (dual) {
                    MelodyPart second = makeComplementaryGuideLine(
                            score.getChordProg(), score.getPart(0));

                    if (second.size() != score.getChordProg().size()) {
                        throw new IllegalStateException(
                                "Duracao incorreta da segunda voz.");
                    }

                    score.addPart(second);
                }
            } else if (score.getPartList().size() == 0) {
                fail(EXIT_FAILURE, "O arquivo .ls nao possui parte melodica.");
            }

            if (tenor || alto) {
                int originalKey = score.getKeySignature();

                score.transposeMelodyInPlace(tenor ? 14 : 9);
                score.transposeChordsAndBassInPlace(tenor ? 2 : 9);

                int writtenKey = originalKey + (tenor ? 2 : 3);

                while (writtenKey > 7) {
                    writtenKey -= 12;
                }

                while (writtenKey < -7) {
                    writtenKey += 12;
                }

                score.setKeySignature(writtenKey);
            }

            ExportToMusicXMLCommand exporter = new ExportToMusicXMLCommand(
                    output,
                    score,
                    0,
                    Transposition.none);
            exporter.execute();

            if (exporter.getError() != null) {
                fail(EXIT_FAILURE, "Falha ao exportar MusicXML.");
            }

            if (dual) {
                File secondOutput = new File(
                        output.getPath() + ".voice2.xml");

                ExportToMusicXMLCommand secondExporter =
                        new ExportToMusicXMLCommand(
                                secondOutput, score, 1,
                                Transposition.none);

                secondExporter.execute();

                if (secondExporter.getError() != null
                        || !secondOutput.isFile()
                        || secondOutput.length() == 0) {
                    fail(EXIT_FAILURE,
                            "Falha ao exportar segunda voz.");
                }
            }

            if (!output.isFile() || output.length() == 0) {
                fail(EXIT_FAILURE, "O arquivo MusicXML nao foi criado.");
            }
        } catch (Throwable throwable) {
            fail(EXIT_FAILURE, "Conversao nao concluida: " + safeMessage(throwable));
        }
    }

    private static void replaceMelodyWithGuideTones(Score score) {
        ChordPart chords = score.getChordProg();
        if (chords == null || chords.getChords().isEmpty() || chords.size() == 0) {
            fail(EXIT_FAILURE, "O arquivo .ls nao possui progressao harmonica.");
        }

        MelodyPart guideTones = makeStrictGuideLine(chords);

        if (guideTones == null || guideTones.size() == 0) {
            fail(EXIT_FAILURE, "O Impro-Visor nao gerou guide tones.");
        }
        if (guideTones.size() != chords.size()) {
            fail(EXIT_FAILURE, "A duracao dos guide tones nao corresponde a harmonia.");
        }

        int melodyPartCount = score.getPartList().size();
        score.clearParts();
        for (int index = 0; index < melodyPartCount; index++) {
            score.delPart(0);
        }
        score.addPart(guideTones);
    }


    private static MelodyPart makeStrictGuideLine(ChordPart chords) {
        MelodyPart melody = new MelodyPart();
        int previous = 67;
        int index = 0;
        boolean first = true;

        for (Integer duration : chords.getChordDurations()) {
            imp.data.Chord chord = chords.getChord(index);

            if (chord.isNOCHORD()) {
                melody.addNote(imp.data.Note.makeRest(duration));
                index += duration;
                continue;
            }

            int root = chord.getRootSemitones();
            imp.data.Note best = null;
            int bestScore = Integer.MAX_VALUE;

            polya.PolylistEnum notes = chord.getSpell().elements();

            while (notes.hasMoreElements()) {
                imp.data.NoteSymbol symbol =
                        (imp.data.NoteSymbol) notes.nextElement();

                imp.data.Note original = symbol.toNote();

                int interval = Math.floorMod(
                        original.getPitch() - root, 12);

                boolean third = interval == 3 || interval == 4;
                boolean seventh = interval == 10 || interval == 11;

                if (!third && !seventh) {
                    continue;
                }

                for (int pitch = 55; pitch <= 79; pitch++) {
                    if (Math.floorMod(pitch - original.getPitch(), 12) != 0) {
                        continue;
                    }

                    int distance = Math.abs(pitch - previous);
                    int score = distance * 2;

                    if (first && !third) {
                        score += 100;
                    }

                    if (score < bestScore) {
                        bestScore = score;
                        best = original.copy();
                        best.setPitch(pitch);
                        best.setAccidental(original.getAccidental());
                        best.setRhythmValue(duration);
                    }
                }
            }

            if (best == null) {
                throw new IllegalArgumentException(
                        "Acorde sem terca ou setima suportada: "
                        + chord.getName());
            }

            melody.addNote(best);
            previous = best.getPitch();
            first = false;
            index += duration;
        }

        return melody;
    }


    private static MelodyPart makeComplementaryGuideLine(
            ChordPart chords, MelodyPart firstLine) {

        MelodyPart melody = new MelodyPart();
        int previous = 72;
        int index = 0;

        for (Integer duration : chords.getChordDurations()) {
            imp.data.Chord chord = chords.getChord(index);

            if (chord.isNOCHORD()) {
                melody.addNote(imp.data.Note.makeRest(duration));
                index += duration;
                continue;
            }

            int root = chord.getRootSemitones();

            imp.data.Note reference = firstLine.getNote(index);

            if (reference == null) {
                throw new IllegalStateException(
                        "Primeira voz ausente.");
            }

            int referenceInterval = Math.floorMod(
                    reference.getPitch() - root, 12);

            boolean requireSeventh =
                    referenceInterval == 3 || referenceInterval == 4;

            imp.data.Note best = null;
            int bestDistance = Integer.MAX_VALUE;

            polya.PolylistEnum notes = chord.getSpell().elements();

            while (notes.hasMoreElements()) {
                imp.data.NoteSymbol symbol =
                        (imp.data.NoteSymbol) notes.nextElement();

                imp.data.Note original = symbol.toNote();

                int interval = Math.floorMod(
                        original.getPitch() - root, 12);

                boolean third = interval == 3 || interval == 4;
                boolean seventh = interval == 10 || interval == 11;

                if (requireSeventh ? !seventh : !third) {
                    continue;
                }

                for (int pitch = 55; pitch <= 79; pitch++) {
                    if (Math.floorMod(
                            pitch - original.getPitch(), 12) != 0) {
                        continue;
                    }

                    int distance = Math.abs(pitch - previous);

                    if (distance < bestDistance) {
                        bestDistance = distance;
                        best = original.copy();
                        best.setPitch(pitch);
                        best.setAccidental(original.getAccidental());
                        best.setRhythmValue(duration);
                    }
                }
            }

            if (best == null) {
                throw new IllegalArgumentException(
                        "Acorde sem grau complementar suportado: "
                        + chord.getName());
            }

            melody.addNote(best);
            previous = best.getPitch();
            index += duration;
        }

        return melody;
    }

    private static void loadVocabulary() throws Exception {
        String vocabularyName = Preferences.getPreference(
                Preferences.DEFAULT_VOCAB_FILE);
        File vocabulary = new File(ImproVisor.getVocabDirectory(), vocabularyName);

        if (!vocabulary.isFile() || !vocabulary.canRead()) {
            throw new IllegalStateException("Vocabulario do Impro-Visor nao encontrado.");
        }

        Polylist rules = Polylist.nil;
        try (InputStream stream = new FileInputStream(vocabulary)) {
            Tokenizer tokenizer = new Tokenizer(stream);
            Object item;
            while ((item = tokenizer.nextSexp()) != Tokenizer.eof) {
                if (item instanceof Polylist && ((Polylist) item).nonEmpty()) {
                    rules = rules.cons(item);
                }
            }
        }

        Advisor advisor = new Advisor();
        advisor.setRules(rules.reverse());
    }

    private static String safeMessage(Throwable throwable) {
        String message = throwable.getMessage();
        return message == null || message.trim().isEmpty()
                ? throwable.getClass().getSimpleName()
                : message;
    }

    private static void fail(int exitCode, String message) {
        System.err.println(message);
        System.exit(exitCode);
    }
}
