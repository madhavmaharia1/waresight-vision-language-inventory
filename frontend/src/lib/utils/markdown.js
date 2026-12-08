/**
 * Minimal, safe Markdown renderer for assistant messages.
 *
 * The chat model replies in Markdown (bold, bullets, headings, inline code). Rendering it as plain text
 * leaves `**Aisle A**` on screen, which is what made the answers look unformatted. This converts the
 * handful of constructs the agent actually emits into HTML — and **escapes everything first**, so shown
 * content is never an injection vector even though it can quote label text read from an image.
 */

function escapeHtml(text) {
	return String(text)
		.replace(/&/g, '&amp;')
		.replace(/</g, '&lt;')
		.replace(/>/g, '&gt;')
		.replace(/"/g, '&quot;')
		.replace(/'/g, '&#39;');
}

function inline(text) {
	return text
		.replace(/`([^`]+)`/g, '<code>$1</code>')
		.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
		.replace(/(^|[\s(])\*([^*\n]+)\*(?=$|[\s).,:;])/g, '$1<em>$2</em>');
}

/**
 * @param {string} source
 * @returns {string} HTML with all input escaped
 */
export function renderMarkdown(source) {
	if (!source) return '';
	const lines = escapeHtml(source).split('\n');
	const out = [];
	let list = null;

	const closeList = () => {
		if (list) {
			out.push(`</${list}>`);
			list = null;
		}
	};

	for (const raw of lines) {
		const line = raw.replace(/\s+$/, '');
		if (!line.trim()) {
			closeList();
			continue;
		}

		const heading = line.match(/^(#{1,4})\s+(.*)$/);
		if (heading) {
			closeList();
			const level = Math.min(heading[1].length + 2, 6);
			out.push(`<h${level}>${inline(heading[2])}</h${level}>`);
			continue;
		}

		const bullet = line.match(/^\s*[-*+]\s+(.*)$/);
		if (bullet) {
			if (list !== 'ul') {
				closeList();
				out.push('<ul>');
				list = 'ul';
			}
			out.push(`<li>${inline(bullet[1])}</li>`);
			continue;
		}

		const numbered = line.match(/^\s*\d+[.)]\s+(.*)$/);
		if (numbered) {
			if (list !== 'ol') {
				closeList();
				out.push('<ol>');
				list = 'ol';
			}
			out.push(`<li>${inline(numbered[1])}</li>`);
			continue;
		}

		closeList();
		out.push(`<p>${inline(line)}</p>`);
	}
	closeList();
	return out.join('');
}
