// Conventional Commits: `tipo(alcance): resumen` en español, imperativo y sin punto final.
export default {
	extends: ['@commitlint/config-conventional'],
	rules: {
		// El resumen puede empezar o incluir nombres propios y siglas (SonarCloud, CI, D7).
		'subject-case': [0],
	},
};
