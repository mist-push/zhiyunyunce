// 智耘云策 - 前端交互脚本

document.addEventListener('DOMContentLoaded', function() {
    // 更新未读预警数量
    updateAlertBadge();

    // 图片上传预览
    const uploadInput = document.getElementById('imageUpload');
    const previewArea = document.getElementById('previewArea');
    if (uploadInput && previewArea) {
        uploadInput.addEventListener('change', function(e) {
            const file = e.target.files[0];
            if (file) {
                const reader = new FileReader();
                reader.onload = function(ev) {
                    previewArea.innerHTML = `
                        <img src="${ev.target.result}" class="image-preview mb-3" id="previewImage">
                        <p class="text-muted small">点击重新选择图片</p>
                    `;
                    previewArea.classList.remove('border-dashed');
                };
                reader.readAsDataURL(file);
            }
        });
    }

    // 预警标记已读
    document.querySelectorAll('.mark-read-btn').forEach(function(btn) {
        btn.addEventListener('click', function(e) {
            e.preventDefault();
            const alertId = this.dataset.alertId;
            fetch('/alerts/' + alertId + '/read', {
                method: 'POST',
                headers: {'X-Requested-With': 'XMLHttpRequest'}
            })
            .then(function(response) { return response.json(); })
            .then(function(data) {
                if (data.status === 'ok') {
                    const card = document.getElementById('alert-' + alertId);
                    if (card) {
                        card.classList.remove('border-start', 'border-warning');
                    }
                    updateAlertBadge();
                }
            });
        });
    });
});

// 更新未读预警数量
function updateAlertBadge() {
    const badge = document.getElementById('alertBadge');
    if (!badge) return;

    fetch('/api/unread-alerts')
        .then(function(response) { return response.json(); })
        .then(function(data) {
            const count = data.count;
            if (count > 0) {
                badge.textContent = count;
                badge.style.display = 'inline';
            } else {
                badge.style.display = 'none';
            }
        })
        .catch(function() {
            // 静默失败
        });
}

// 自动刷新预警数量（每60秒）
setInterval(updateAlertBadge, 60000);
