/**
 * Modal Dialog Component
 * Accessible modal with focus trap and keyboard support
 */

class ModalManager {
  constructor() {
    this.overlay = null;
    this.modal = null;
    this.titleEl = null;
    this.bodyEl = null;
    this.footerEl = null;
    this.closeBtn = null;
    this.previousActiveElement = null;
    this.focusableElements = [];
    this.init();
  }

  init() {
    this.overlay = document.getElementById('modalOverlay');
    this.modal = this.overlay?.querySelector('.modal');
    this.titleEl = this.overlay?.querySelector('#modalTitle');
    this.bodyEl = this.overlay?.querySelector('#modalBody');
    this.footerEl = this.overlay?.querySelector('#modalFooter');
    this.closeBtn = this.overlay?.querySelector('#modalClose');

    if (this.closeBtn) {
      this.closeBtn.addEventListener('click', () => this.hide());
    }

    if (this.overlay) {
      this.overlay.addEventListener('click', (e) => {
        if (e.target === this.overlay) this.hide();
      });
    }

    document.addEventListener('keydown', (e) => this.handleKeydown(e));
  }

  handleKeydown(e) {
    if (!this.isOpen()) return;

    if (e.key === 'Escape') {
      e.preventDefault();
      this.hide();
      return;
    }

    if (e.key === 'Tab') {
      this.trapFocus(e);
    }
  }

  trapFocus(e) {
    if (!this.modal) return;

    this.focusableElements = this.modal.querySelectorAll(
      'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
    );

    const firstElement = this.focusableElements[0];
    const lastElement = this.focusableElements[this.focusableElements.length - 1];

    if (e.shiftKey) {
      if (document.activeElement === firstElement) {
        e.preventDefault();
        lastElement?.focus();
      }
    } else {
      if (document.activeElement === lastElement) {
        e.preventDefault();
        firstElement?.focus();
      }
    }
  }

  isOpen() {
    return this.overlay && !this.overlay.hidden;
  }

  show({ title = '', body = '', buttons = [], showClose = true } = {}) {
    if (!this.overlay || !this.modal) return;

    this.previousActiveElement = document.activeElement;

    this.titleEl.textContent = title;
    this.bodyEl.innerHTML = typeof body === 'string' ? body : '';
    if (body instanceof HTMLElement) {
      this.bodyEl.innerHTML = '';
      this.bodyEl.appendChild(body);
    }

    this.footerEl.innerHTML = '';
    buttons.forEach(btn => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = `btn ${btn.class || 'btn-secondary'}`;
      button.textContent = btn.text;
      button.addEventListener('click', () => {
        const result = btn.onclick?.();
        if (result !== false) this.hide();
      });
      this.footerEl.appendChild(button);
    });

    this.closeBtn.style.display = showClose ? 'flex' : 'none';

    this.overlay.hidden = false;
    this.overlay.offsetHeight;
    this.modal.focus();

    setTimeout(() => {
      const firstFocusable = this.modal.querySelector(
        'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
      );
      firstFocusable?.focus();
    }, 0);
  }

  hide() {
    if (!this.overlay) return;

    this.overlay.hidden = true;
    this.titleEl.textContent = '';
    this.bodyEl.innerHTML = '';
    this.footerEl.innerHTML = '';

    if (this.previousActiveElement) {
      this.previousActiveElement.focus();
      this.previousActiveElement = null;
    }
  }

  confirm({ title = 'Confirm', message = 'Are you sure?', confirmText = 'Confirm', cancelText = 'Cancel', variant = 'danger' } = {}) {
    return new Promise((resolve) => {
      const bodyEl = document.createElement('p');
      bodyEl.textContent = message; // textContent: never inject message as HTML
      this.show({
        title,
        body: bodyEl,
        buttons: [
          {
            text: cancelText,
            class: 'btn-secondary',
            onclick: () => resolve(false)
          },
          {
            text: confirmText,
            class: `btn-${variant}`,
            onclick: () => resolve(true)
          }
        ]
      });
    });
  }
}

export const modal = new ModalManager();
