// shortcut: keep flutter/material.dart for Milestone 2.1 placeholder; migrate to material_ui in Milestone 2.3
// ignore: deprecated_member_use
import 'package:flutter/material.dart';

void main() {
  runApp(const NotaLensApp());
}

class NotaLensApp extends StatelessWidget {
  const NotaLensApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'NotaLens',
      theme: ThemeData(
        colorSchemeSeed: Colors.teal,
        useMaterial3: true,
      ),
      home: Scaffold(
        appBar: AppBar(title: const Text('NotaLens')),
        body: const Center(
          child: Padding(
            padding: EdgeInsets.all(24),
            child: Text(
              'Fondasi Fase 2 — layar Input, Riwayat, dan Laporan menyusul di Milestone 2.3.',
              textAlign: TextAlign.center,
            ),
          ),
        ),
      ),
    );
  }
}
